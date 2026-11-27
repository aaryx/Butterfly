"use strict";

/**
 * Isolated, non-executing TypeScript & JavaScript AST/TypeChecker extractor.
 *
 * Reads a JSON request from stdin:
 *   {
 *     "files": { "rel/path.ts": "source text", ... },
 *     "targets": [ { "path": "rel/path.ts", "module": "rel.path", "isTest": false }, ... ],
 *     "tsconfig": { "baseUrl": ".", "paths": { "@/*": ["src/*"] } } | null,
 *     "maxOutputBytes": 8388608
 *   }
 *
 * Security invariants:
 * - Never requires, imports, evaluates, or executes any file from the analyzed repository.
 * - Custom in-memory ts.CompilerHost serves only the supplied snapshot files plus
 *   built-in TypeScript lib.*.d.ts files shipped alongside this worker.
 */

const crypto = require("crypto");
const fs = require("fs");
const path = require("path");

const os = require("os");

function loadTs() {
  const envPkg = (process.env.BUTTERFLY_TS_PACKAGE_DIR || "").trim();
  const envRoot = (process.env.BUTTERFLY_TS_BACKEND || "").trim();
  const candidates = [];
  if (envPkg) {
    candidates.push(envPkg);
  }
  if (envRoot) {
    candidates.push(path.join(envRoot, "node_modules", "typescript"));
    candidates.push(envRoot);
  }
  candidates.push(
    path.join(process.cwd(), ".butterfly-backends", "ts", "node_modules", "typescript"),
    path.join(os.homedir(), ".butterfly", "backends", "ts", "node_modules", "typescript"),
    path.resolve(__dirname, "..", ".butterfly-backends", "ts", "node_modules", "typescript"),
    path.resolve(__dirname, "node_modules", "typescript")
  );
  for (const modPath of candidates) {
    if (modPath && fs.existsSync(modPath)) {
      return require(modPath);
    }
  }
  return require("typescript");
}

function sha16(text) {
  return crypto.createHash("sha256").update(String(text || ""), "utf8").digest("hex").slice(0, 16);
}

function toPosix(p) {
  return String(p || "").replace(/\\/g, "/");
}

function normalizeVirtual(p) {
  let out = toPosix(path.posix.normalize(toPosix(p)));
  if (out.startsWith("/repo/")) {
    out = out.slice(6);
  } else if (out === "/repo") {
    out = "";
  }
  return out.replace(/^\/+/, "");
}

function readAllStdin() {
  return fs.readFileSync(0, "utf8");
}

function createVirtualHost(ts, filesMap) {
  const virtualFiles = new Map();
  for (const [rel, text] of Object.entries(filesMap)) {
    const clean = normalizeVirtual(rel);
    virtualFiles.set(`/repo/${clean}`, String(text));
  }
  const tsLibDir = path.dirname(ts.getDefaultLibFilePath({ target: ts.ScriptTarget.ESNext }));

  return {
    getSourceFile(fileName, languageVersion, onError) {
      const norm = toPosix(fileName);
      let text = virtualFiles.get(norm);
      if (text === undefined && norm.startsWith(toPosix(tsLibDir))) {
        try {
          text = fs.readFileSync(fileName, "utf8");
        } catch (err) {
          if (onError) onError(String(err));
          return undefined;
        }
      }
      if (text === undefined) return undefined;
      return ts.createSourceFile(fileName, text, languageVersion, true);
    },
    getDefaultLibFileName: (opts) => path.join(tsLibDir, ts.getDefaultLibFileName(opts)),
    writeFile: () => {},
    getCurrentDirectory: () => "/repo",
    getCanonicalFileName: (f) => toPosix(f),
    useCaseSensitiveFileNames: () => true,
    getNewLine: () => "\n",
    fileExists(fileName) {
      const norm = toPosix(fileName);
      if (virtualFiles.has(norm)) return true;
      if (norm.startsWith(toPosix(tsLibDir))) {
        return fs.existsSync(fileName);
      }
      return false;
    },
    readFile(fileName) {
      const norm = toPosix(fileName);
      if (virtualFiles.has(norm)) return virtualFiles.get(norm);
      if (norm.startsWith(toPosix(tsLibDir)) && fs.existsSync(fileName)) {
        return fs.readFileSync(fileName, "utf8");
      }
      return undefined;
    },
    directoryExists(dirName) {
      const prefix = toPosix(dirName).replace(/\/+$/, "") + "/";
      for (const k of virtualFiles.keys()) {
        if (k.startsWith(prefix)) return true;
      }
      return false;
    },
    getDirectories: () => [],
  };
}

function stripCommentsAndWs(ts, text) {
  const scanner = ts.createScanner(ts.ScriptTarget.Latest, true, ts.LanguageVariant.TSX, text);
  const tokens = [];
  while (true) {
    const tok = scanner.scan();
    if (tok === ts.SyntaxKind.EndOfFileToken) break;
    tokens.push(`${tok}:${scanner.getTokenText()}`);
  }
  return tokens.join("\n");
}

function extractCalleeParts(ts, expr) {
  const parts = [];
  let cur = expr;
  while (cur) {
    if (ts.isIdentifier(cur)) {
      parts.unshift(cur.text);
      return { parts, bracketDynamic: false, chainedNew: null, chainedCall: null };
    }
    if (cur.kind === ts.SyntaxKind.ThisKeyword) {
      parts.unshift("this");
      return { parts, bracketDynamic: false, chainedNew: null, chainedCall: null };
    }
    if (cur.kind === ts.SyntaxKind.SuperKeyword) {
      parts.unshift("super");
      return { parts, bracketDynamic: false, chainedNew: null, chainedCall: null };
    }
    if (ts.isPropertyAccessExpression(cur) || ts.isPropertyAccessChain(cur)) {
      parts.unshift(cur.name.text);
      cur = cur.expression;
      continue;
    }
    if (ts.isNonNullExpression(cur)) {
      cur = cur.expression;
      continue;
    }
    if (ts.isElementAccessExpression(cur) || ts.isElementAccessChain(cur)) {
      return { parts: [], bracketDynamic: true, chainedNew: null, chainedCall: null };
    }
    if (ts.isNewExpression(cur) && parts.length > 0) {
      const inner = extractCalleeParts(ts, cur.expression);
      return {
        parts: inner.parts.concat(parts),
        bracketDynamic: inner.bracketDynamic,
        chainedNew: inner.parts,
        chainedCall: null,
      };
    }
    if ((ts.isCallExpression(cur) || ts.isCallChain(cur)) && parts.length > 0) {
      const inner = extractCalleeParts(ts, cur.expression);
      return {
        parts: [],
        bracketDynamic: inner.bracketDynamic,
        chainedNew: null,
        chainedCall: { receiver: inner.parts, tail: parts },
      };
    }
    if (ts.isParenthesizedExpression(cur)) {
      cur = cur.expression;
      continue;
    }
    return { parts: [], bracketDynamic: false, chainedNew: null, chainedCall: null };
  }
  return { parts: [], bracketDynamic: false, chainedNew: null, chainedCall: null };
}

function extractStringLiteral(ts, node) {
  if (!node) return null;
  if (ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node)) {
    return node.text;
  }
  return null;
}

function hasDecorator(ts, node) {
  const mods = ts.canHaveDecorators(node) ? ts.getDecorators(node) : undefined;
  return (mods || []).map((d) => d.expression.getText());
}

function isNodeExported(ts, node) {
  if (ts.canHaveModifiers(node)) {
    const mods = ts.getModifiers(node) || [];
    return mods.some(
      (m) => m.kind === ts.SyntaxKind.ExportKeyword || m.kind === ts.SyntaxKind.DefaultKeyword
    );
  }
  return false;
}

function isDefaultExported(ts, node) {
  if (ts.canHaveModifiers(node)) {
    const mods = ts.getModifiers(node) || [];
    return mods.some((m) => m.kind === ts.SyntaxKind.DefaultKeyword);
  }
  return false;
}

function stripGenericWrappers(name) {
  return String(name || "").replace(/<.*>/g, "").trim();
}

function lineOf(sf, pos) {
  return sf.getLineAndCharacterOfPosition(pos).line + 1;
}

function collectParamNames(ts, params) {
  const out = [];
  for (const p of params || []) {
    if (ts.isIdentifier(p.name)) out.push(p.name.text);
    else out.push(p.name.getText());
  }
  return out;
}

function collectParamSignatures(ts, params) {
  return (params || []).map((p) => {
    const name = ts.isIdentifier(p.name) ? p.name.text : p.name.getText();
    const typeText = p.type ? p.type.getText() : "";
    const defText = p.initializer ? `=${p.initializer.getText()}` : "";
    const opt = p.questionToken ? "?" : "";
    return `${name}${opt}${typeText ? ":" + typeText : ""}${defText}`;
  });
}

function collectScopeBindings(ts, bodyNode, initialLocals) {
  const locals = new Set(initialLocals || []);
  const assignments = Object.create(null);
  const attrBindings = Object.create(null);

  function addAssign(name, entry) {
    if (!Object.prototype.hasOwnProperty.call(assignments, name)) assignments[name] = [];
    assignments[name].push(entry);
  }

  function extractRhs(init) {
    if (!init) return { kind: "unknown" };
    if (ts.isParenthesizedExpression(init)) return extractRhs(init.expression);
    if (ts.isAsExpression(init) || ts.isSatisfiesExpression(init)) return extractRhs(init.expression);
    if (ts.isAwaitExpression(init)) return extractRhs(init.expression);
    if (ts.isIdentifier(init)) return { kind: "name", parts: [init.text] };
    if (ts.isPropertyAccessExpression(init)) {
      const r = extractCalleeParts(ts, init);
      if (r.parts.length) return { kind: "name", parts: r.parts };
    }
    if (ts.isNewExpression(init)) {
      const r = extractCalleeParts(ts, init.expression);
      if (r.parts.length) return { kind: "ctor", parts: r.parts };
    }
    if (ts.isCallExpression(init)) {
      const r = extractCalleeParts(ts, init.expression);
      if (r.parts.length) return { kind: "ctor", parts: r.parts };
    }
    return { kind: "unknown" };
  }

  function walkStmt(node) {
    if (!node) return;
    // Register nested named FunctionDeclarations as local names in the enclosing
    // scope (without treating them as mutable alias assignments), and do not
    // descend across function/class boundaries.
    if (node !== bodyNode && ts.isFunctionDeclaration(node)) {
      if (node.name) locals.add(node.name.text);
      return;
    }
    if (
      node !== bodyNode &&
      (ts.isFunctionExpression(node) ||
        ts.isArrowFunction(node) ||
        ts.isClassDeclaration(node))
    ) {
      return;
    }
    if (ts.isVariableDeclaration(node) && ts.isIdentifier(node.name)) {
      locals.add(node.name.text);
      addAssign(node.name.text, extractRhs(node.initializer));
    } else if (
      ts.isBinaryExpression(node) &&
      node.operatorToken.kind === ts.SyntaxKind.EqualsToken
    ) {
      if (ts.isIdentifier(node.left)) {
        locals.add(node.left.text);
        addAssign(node.left.text, extractRhs(node.right));
      } else if (
        ts.isPropertyAccessExpression(node.left) &&
        node.left.expression.kind === ts.SyntaxKind.ThisKeyword
      ) {
        const rhs = extractRhs(node.right);
        if (rhs.kind === "ctor" || rhs.kind === "name") {
          const propName = node.left.name.text;
          if (!Object.prototype.hasOwnProperty.call(attrBindings, propName)) attrBindings[propName] = [];
          attrBindings[propName].push(rhs);
        }
      }
    }
    ts.forEachChild(node, walkStmt);
  }

  walkStmt(bodyNode);
  return { locals: Array.from(locals).sort(), assignments, attrBindings };
}

function resolveCallViaChecker(ts, checker, sf, callNode, calleeInfo) {
  if (!checker || !callNode || !callNode.expression) return null;
  if (calleeInfo.bracketDynamic) return null;
  if (calleeInfo.parts.length === 1 && ["eval", "Function", "Proxy", "require"].includes(calleeInfo.parts[0])) {
    return null;
  }

  let expr = callNode.expression;
  while (expr && (ts.isParenthesizedExpression(expr) || ts.isNonNullExpression(expr))) {
    expr = expr.expression;
  }
  if (!expr) return null;

  function hasUnsafeType(t, depth) {
    if (!t || depth > 3) return true;
    if (
      t.flags &
      (ts.TypeFlags.Any |
        ts.TypeFlags.Unknown |
        ts.TypeFlags.Never |
        ts.TypeFlags.Void |
        ts.TypeFlags.TypeParameter)
    ) {
      return true;
    }
    if (t.isUnion && t.isUnion()) {
      const nonNull = t.types.filter(
        (x) => !(x.flags & (ts.TypeFlags.Undefined | ts.TypeFlags.Null | ts.TypeFlags.Void))
      );
      if (nonNull.length === 0) return true;
      for (const branch of nonNull) {
        if (hasUnsafeType(branch, depth + 1)) return true;
      }
    }
    return false;
  }

  if (ts.isPropertyAccessExpression(expr) || ts.isPropertyAccessChain(expr)) {
    let recvExpr = expr.expression;
    while (recvExpr && (ts.isParenthesizedExpression(recvExpr) || ts.isNonNullExpression(recvExpr))) {
      recvExpr = recvExpr.expression;
    }
    if (recvExpr && recvExpr.kind !== ts.SyntaxKind.ThisKeyword && recvExpr.kind !== ts.SyntaxKind.SuperKeyword) {
      let recvSym = checker.getSymbolAtLocation(recvExpr);
      if (recvSym && (recvSym.flags & ts.SymbolFlags.Alias)) {
        try {
          recvSym = checker.getAliasedSymbol(recvSym);
        } catch {
          recvSym = null;
        }
      }
      const isModuleNsOrClass =
        recvSym &&
        (recvSym.flags &
          (ts.SymbolFlags.ValueModule | ts.SymbolFlags.NamespaceModule | ts.SymbolFlags.Class));
      if (!isModuleNsOrClass) {
        const recvType = checker.getTypeAtLocation(recvExpr);
        if (hasUnsafeType(recvType, 0)) return null;
      }
    }
  } else if (ts.isIdentifier(expr)) {
    const exprType = checker.getTypeAtLocation(expr);
    if (hasUnsafeType(exprType, 0)) return null;
  }

  function concreteTargetFromDecl(decl) {
    if (!decl) return null;
    const declSf = decl.getSourceFile ? decl.getSourceFile() : null;
    if (!declSf || declSf.isDeclarationFile) return null;
    const rawPosix = toPosix(path.posix.normalize(toPosix(declSf.fileName || "")));
    if (!rawPosix.startsWith("/repo/") || rawPosix.includes("node_modules/")) return null;
    const relPath = rawPosix.slice("/repo/".length);

    if (
      ts.isParameter(decl) ||
      ts.isMethodSignature(decl) ||
      ts.isCallSignatureDeclaration(decl) ||
      ts.isConstructSignatureDeclaration(decl) ||
      ts.isFunctionTypeNode(decl) ||
      ts.isPropertySignature(decl)
    ) {
      return null;
    }

    if (ts.isFunctionDeclaration(decl) && decl.body && decl.name) {
      return {
        path: relPath,
        lineno: lineOf(declSf, decl.getStart(declSf)),
        name: decl.name.text,
        parent_name: null,
        is_ctor: false,
      };
    }
    if (ts.isMethodDeclaration(decl) && decl.body && decl.name) {
      const clsNode =
        decl.parent && ts.isClassDeclaration(decl.parent) && decl.parent.name
          ? decl.parent.name.text
          : null;
      const mname = ts.isIdentifier(decl.name) ? decl.name.text : decl.name.getText(declSf);
      return {
        path: relPath,
        lineno: lineOf(declSf, decl.getStart(declSf)),
        name: mname,
        parent_name: clsNode,
        is_ctor: false,
      };
    }
    if (ts.isConstructorDeclaration(decl) && decl.body) {
      const clsNode =
        decl.parent && ts.isClassDeclaration(decl.parent) && decl.parent.name
          ? decl.parent.name.text
          : null;
      return {
        path: relPath,
        lineno: lineOf(declSf, decl.getStart(declSf)),
        name: "constructor",
        parent_name: clsNode,
        is_ctor: true,
      };
    }
    if ((ts.isArrowFunction(decl) || ts.isFunctionExpression(decl)) && decl.body) {
      if (decl.parent && ts.isVariableDeclaration(decl.parent) && ts.isIdentifier(decl.parent.name)) {
        return {
          path: relPath,
          lineno: lineOf(declSf, decl.parent.getStart(declSf)),
          name: decl.parent.name.text,
          parent_name: null,
          is_ctor: false,
        };
      }
      if (decl.parent && ts.isPropertyAssignment(decl.parent) && ts.isIdentifier(decl.parent.name)) {
        return {
          path: relPath,
          lineno: lineOf(declSf, decl.parent.getStart(declSf)),
          name: decl.parent.name.text,
          parent_name: null,
          is_ctor: false,
        };
      }
      return null;
    }
    if (ts.isClassDeclaration(decl) && decl.name && ts.isNewExpression(callNode)) {
      return {
        path: relPath,
        lineno: lineOf(declSf, decl.getStart(declSf)),
        name: decl.name.text,
        parent_name: null,
        is_ctor: true,
      };
    }
    return null;
  }

  const targetKeys = new Map();
  function considerDecl(decl) {
    const info = concreteTargetFromDecl(decl);
    if (!info) return false;
    const key = `${info.path}:${info.lineno}:${info.name}`;
    targetKeys.set(key, info);
    return true;
  }

  const symLoc =
    ts.isPropertyAccessExpression(expr) || ts.isPropertyAccessChain(expr) ? expr.name : expr;
  let sym = checker.getSymbolAtLocation(symLoc);
  if (sym && (sym.flags & ts.SymbolFlags.Alias)) {
    try {
      sym = checker.getAliasedSymbol(sym);
    } catch {
      sym = null;
    }
  }
  if (sym) {
    const decls = sym.getDeclarations ? sym.getDeclarations() : [];
    for (const d of decls || []) {
      if (ts.isParameter(d)) return null;
      considerDecl(d);
    }
  }
  if (targetKeys.size === 1) {
    return Array.from(targetKeys.values())[0];
  }
  if (targetKeys.size > 1) {
    return null;
  }

  const sig = checker.getResolvedSignature(callNode);
  if (sig && sig.declaration) {
    if (considerDecl(sig.declaration) && targetKeys.size === 1) {
      return Array.from(targetKeys.values())[0];
    }
  }
  return null;
}

function processSourceFile(ts, sf, targetInfo, checker, program) {
  const relPath = targetInfo.path;
  const modName = targetInfo.module;
  const isTest = Boolean(targetInfo.isTest);
  const fullText = sf.getFullText();

  const ir = {
    path: relPath,
    module: modName,
    language: targetInfo.language || "typescript",
    status: sf.parseDiagnostics && sf.parseDiagnostics.length ? "parse_error" : "ok",
    content_hash: targetInfo.contentHash || "",
    error: sf.parseDiagnostics && sf.parseDiagnostics.length
      ? sf.parseDiagnostics.map((d) => ts.flattenDiagnosticMessageText(d.messageText, " ")).slice(0, 3).join("; ")
      : null,
    is_package: relPath.endsWith("/index.ts") || relPath.endsWith("/index.tsx") || relPath.endsWith("/index.js"),
    is_test_file: isTest,
    symbols: [],
    imports: [],
    exports: [],
    calls: [],
    type_refs: [],
    references: [],
    decorators: [],
    sql: [],
    env_reads: [],
    config_declarations: [],
    unresolved: [],
    module_hash: sha16(stripCommentsAndWs(ts, fullText)),
    diagnostics: [],
    all_exports: [],
    scope_bindings: Object.create(null),
    class_attributes: Object.create(null),
    router_prefixes: Object.create(null),
    event_namespaces: Object.create(null),
  };

  function resolveModuleSpecifier(spec) {
    if (!spec) return null;
    const compilerOpts = program.getCompilerOptions();
    const res = ts.resolveModuleName(spec, sf.fileName, compilerOpts, program.__host || createVirtualHost(ts, {}));
    if (res && res.resolvedModule && res.resolvedModule.resolvedFileName) {
      const rfn = normalizeVirtual(res.resolvedModule.resolvedFileName);
      if (!rfn.includes("node_modules/")) {
        return rfn;
      }
    }
    return null;
  }

  const scopeStack = [modName];
  const classStack = [];
  const localsStack = [new Set()];
  const moduleBindings = collectScopeBindings(ts, sf, []);
  ir.scope_bindings[modName] = {
    locals: moduleBindings.locals,
    assignments: moduleBindings.assignments,
  };

  function addSymbol(sym) {
    ir.symbols.push(sym);
  }

  function recordFunc(node, name, kind, parent, enclosingClass, declLine) {
    const qn = parent ? `${parent}.${name}` : `${modName}.${name}`;
    const startLine = declLine || lineOf(sf, node.getStart(sf));
    const endLine = lineOf(sf, node.getEnd());
    const params = collectParamSignatures(ts, node.parameters);
    const paramNames = collectParamNames(ts, node.parameters);
    const returns = node.type ? node.type.getText(sf) : null;
    const isAsync = Boolean(
      ts.canHaveModifiers(node) &&
        (ts.getModifiers(node) || []).some((m) => m.kind === ts.SyntaxKind.AsyncKeyword)
    );
    const isDef = isDefaultExported(ts, node);
    const bodyText = node.body ? node.body.getText(sf) : "";
    const sigText = `${params.join(",")}=>${returns || ""}`;

    if (isDef && !parent) {
      ir.all_exports.push("default");
      ir.exports.push({
        name: "default",
        target: name,
        source: null,
        lineno: startLine,
        is_default: true,
        is_reexport: false,
      });
    }

    for (const p of node.parameters || []) {
      if (p.type) {
        const baseType = stripGenericWrappers(p.type.getText(sf));
        if (/^[A-Za-z_][A-Za-z0-9_]*$/.test(baseType)) {
          ir.type_refs.push({
            enclosing: qn,
            symbol: p.name.getText(sf),
            type_name: baseType,
            lineno: lineOf(sf, p.getStart(sf)),
            role: "param",
          });
        }
      }
    }
    if (node.type) {
      const retRaw = node.type.getText(sf);
      const innerMatch = /^(?:Promise|Array|Observable)<([A-Za-z_][A-Za-z0-9_]*)>$/.exec(retRaw.trim());
      const retType = innerMatch ? innerMatch[1] : stripGenericWrappers(retRaw);
      if (/^[A-Za-z_][A-Za-z0-9_]*$/.test(retType)) {
        ir.type_refs.push({
          enclosing: qn,
          symbol: qn,
          type_name: retType,
          lineno: lineOf(sf, node.type.getStart(sf)),
          role: "return",
        });
      }
    }

    addSymbol({
      qualname: qn,
      name,
      kind: isTest && !parent && /^(test|it|describe)$/.test(name) ? "test" : kind,
      language: ir.language,
      lineno: startLine,
      end_lineno: endLine,
      parent,
      enclosing_class: enclosingClass,
      is_async: isAsync,
      exported: isNodeExported(ts, node) || ir.all_exports.includes(name),
      decorators: hasDecorator(ts, node),
      params,
      returns,
      hashes: {
        body: sha16(stripCommentsAndWs(ts, bodyText)),
        signature: sha16(sigText),
      },
      docstring_hash: null,
      bases: [],
      members: [],
    });

    const paramAnnotations = {};
    for (const p of node.parameters || []) {
      if (p.type && ts.isIdentifier(p.name)) {
        const baseType = stripGenericWrappers(p.type.getText(sf));
        if (/^[A-Za-z_][A-Za-z0-9_]*$/.test(baseType)) {
          paramAnnotations[p.name.text] = baseType;
        }
      }
    }

    if (node.body) {
      const outer = new Set(localsStack[localsStack.length - 1]);
      const sc = collectScopeBindings(ts, node.body, paramNames);
      ir.scope_bindings[qn] = {
        locals: sc.locals,
        assignments: sc.assignments,
        annotations: paramAnnotations,
      };
      if (enclosingClass && Object.keys(sc.attrBindings).length > 0) {
        if (!ir.class_attributes[enclosingClass]) ir.class_attributes[enclosingClass] = { annotated: {}, assigned: {} };
        Object.assign(ir.class_attributes[enclosingClass].assigned, sc.attrBindings);
      }
      scopeStack.push(qn);
      localsStack.push(new Set([...outer, ...sc.locals]));
      visitNode(node.body);
      localsStack.pop();
      scopeStack.pop();
    }
  }

  function visitNode(node) {
    if (!node) return;

    // Import declaration (ES6 + TypeScript)
    if (ts.isImportDeclaration(node) && ts.isStringLiteral(node.moduleSpecifier)) {
      const spec = node.moduleSpecifier.text;
      const lineno = lineOf(sf, node.getStart(sf));
      const names = [];
      const clause = node.importClause;
      if (clause) {
        if (clause.name) {
          names.push(["default", clause.name.text]);
        }
        if (clause.namedBindings) {
          if (ts.isNamespaceImport(clause.namedBindings)) {
            names.push(["*", clause.namedBindings.name.text]);
          } else if (ts.isNamedImports(clause.namedBindings)) {
            for (const el of clause.namedBindings.elements) {
              const orig = el.propertyName ? el.propertyName.text : el.name.text;
              names.push([orig, el.name.text]);
            }
          }
        }
      }
      const resolvedPath = resolveModuleSpecifier(spec);
      ir.imports.push({
        source: spec,
        resolved_module: resolvedPath,
        level: spec.startsWith(".") ? 1 : 0,
        names,
        lineno,
        local: false,
        import_kind: "es_import",
      });
      return;
    }

    // export default <Identifier>
    if (ts.isExportAssignment(node) && ts.isIdentifier(node.expression)) {
      ir.all_exports.push("default");
      ir.exports.push({
        name: "default",
        target: node.expression.text,
        source: null,
        lineno: lineOf(sf, node.getStart(sf)),
        is_default: true,
        is_reexport: false,
      });
      return;
    }

    // Export declarations: export { a, b as c } from './x' | export * from './x' | export { a }
    if (ts.isExportDeclaration(node)) {
      const lineno = lineOf(sf, node.getStart(sf));
      const spec = node.moduleSpecifier && ts.isStringLiteral(node.moduleSpecifier)
        ? node.moduleSpecifier.text
        : null;
      const resolvedPath = spec ? resolveModuleSpecifier(spec) : null;
      if (node.exportClause && ts.isNamedExports(node.exportClause)) {
        for (const el of node.exportClause.elements) {
          const orig = el.propertyName ? el.propertyName.text : el.name.text;
          ir.exports.push({
            name: el.name.text,
            target: orig,
            source: resolvedPath || spec,
            lineno,
            is_default: el.name.text === "default",
            is_reexport: Boolean(spec),
          });
          ir.all_exports.push(el.name.text);
        }
        if (spec) {
          ir.imports.push({
            source: spec,
            resolved_module: resolvedPath,
            level: spec.startsWith(".") ? 1 : 0,
            names: node.exportClause.elements.map((el) => [
              el.propertyName ? el.propertyName.text : el.name.text,
              el.name.text,
            ]),
            lineno,
            local: false,
            import_kind: "es_reexport",
          });
        }
      } else if (!node.exportClause && spec) {
        ir.exports.push({
          name: "*",
          target: "*",
          source: resolvedPath || spec,
          lineno,
          is_default: false,
          is_reexport: true,
        });
        ir.imports.push({
          source: spec,
          resolved_module: resolvedPath,
          level: spec.startsWith(".") ? 1 : 0,
          names: [["*", null]],
          lineno,
          local: false,
          import_kind: "es_star_reexport",
        });
      }
      return;
    }

    // Function declaration
    if (ts.isFunctionDeclaration(node) && node.name) {
      const curParent = scopeStack.length > 1 ? scopeStack[scopeStack.length - 1] : null;
      const curClass = classStack.length ? classStack[classStack.length - 1] : null;
      if (isNodeExported(ts, node)) ir.all_exports.push(node.name.text);
      recordFunc(node, node.name.text, "function", curParent, curClass);
      return;
    }

    // Class declaration
    if (ts.isClassDeclaration(node) && node.name) {
      const clsName = node.name.text;
      const qn = `${modName}.${clsName}`;
      const bases = [];
      for (const h of node.heritageClauses || []) {
        for (const t of h.types || []) {
          bases.push(t.expression.getText(sf));
        }
      }
      if (isNodeExported(ts, node)) ir.all_exports.push(clsName);
      if (isDefaultExported(ts, node)) {
        ir.all_exports.push("default");
        ir.exports.push({
          name: "default",
          target: clsName,
          source: null,
          lineno: lineOf(sf, node.getStart(sf)),
          is_default: true,
          is_reexport: false,
        });
      }
      const classAttrAnnotated = {};
      const members = [];
      for (const m of node.members || []) {
        if (ts.isPropertyDeclaration(m) && ts.isIdentifier(m.name)) {
          const tname = m.type ? m.type.getText(sf) : "";
          members.push({ name: m.name.text, type: tname });
          if (m.type) classAttrAnnotated[m.name.text] = tname;
        }
      }
      if (Object.keys(classAttrAnnotated).length) {
        ir.class_attributes[qn] = { annotated: classAttrAnnotated, assigned: {} };
      }
      addSymbol({
        qualname: qn,
        name: clsName,
        kind: "class",
        language: ir.language,
        lineno: lineOf(sf, node.getStart(sf)),
        end_lineno: lineOf(sf, node.getEnd()),
        parent: null,
        enclosing_class: null,
        is_async: false,
        exported: isNodeExported(ts, node),
        decorators: hasDecorator(ts, node),
        params: [],
        returns: null,
        hashes: {
          body: sha16(stripCommentsAndWs(ts, node.getText(sf))),
          bases: sha16(bases.join(",")),
        },
        bases,
        members,
      });
      scopeStack.push(qn);
      classStack.push(qn);
      for (const m of node.members || []) {
        if (ts.isMethodDeclaration(m) && m.name) {
          const mname = ts.isIdentifier(m.name) ? m.name.text : m.name.getText(sf);
          recordFunc(m, mname, "method", qn, qn);
        } else if (ts.isConstructorDeclaration(m)) {
          recordFunc(m, "constructor", "method", qn, qn);
        } else {
          visitNode(m);
        }
      }
      classStack.pop();
      scopeStack.pop();
      return;
    }

    // Interface / TypeAlias / Enum
    if (ts.isInterfaceDeclaration(node) || ts.isTypeAliasDeclaration(node) || ts.isEnumDeclaration(node)) {
      const name = node.name.text;
      const qn = `${modName}.${name}`;
      const kind = ts.isInterfaceDeclaration(node)
        ? "interface"
        : ts.isEnumDeclaration(node)
        ? "class"
        : "type_alias";
      if (isNodeExported(ts, node)) ir.all_exports.push(name);
      const members = [];
      if (ts.isInterfaceDeclaration(node)) {
        for (const m of node.members || []) {
          if (ts.isPropertySignature(m) && m.name) {
            members.push({
              name: ts.isIdentifier(m.name) ? m.name.text : m.name.getText(sf),
              type: m.type ? m.type.getText(sf) : "unknown",
              optional: m.questionToken ? "true" : "false",
            });
          }
        }
      }
      addSymbol({
        qualname: qn,
        name,
        kind,
        language: ir.language,
        lineno: lineOf(sf, node.getStart(sf)),
        end_lineno: lineOf(sf, node.getEnd()),
        parent: null,
        enclosing_class: null,
        is_async: false,
        exported: isNodeExported(ts, node),
        params: [],
        returns: null,
        hashes: {
          body: sha16(stripCommentsAndWs(ts, node.getText(sf))),
          signature: sha16(stripCommentsAndWs(ts, node.getText(sf))),
        },
        bases: [],
        members,
      });
      return;
    }

    // Variable statements: arrow functions, function expressions, constants, EventBus/env reads
    if (ts.isVariableStatement(node)) {
      const exported = isNodeExported(ts, node);
      for (const decl of node.declarationList.declarations || []) {
        if (!ts.isIdentifier(decl.name)) {
          ts.forEachChild(decl, visitNode);
          continue;
        }
        const name = decl.name.text;
        const init = decl.initializer;
        if (exported && scopeStack.length === 1) ir.all_exports.push(name);
        if (init && (ts.isArrowFunction(init) || ts.isFunctionExpression(init))) {
          const curParent = scopeStack.length > 1 ? scopeStack[scopeStack.length - 1] : null;
          const curClass = classStack.length ? classStack[classStack.length - 1] : null;
          recordFunc(init, name, "function", curParent, curClass, lineOf(sf, decl.getStart(sf)));
          continue;
        }
        if (scopeStack.length === 1) {
          const qn = `${modName}.${name}`;
          const valText = init ? init.getText(sf) : "";
          addSymbol({
            qualname: qn,
            name,
            kind: "constant",
            language: ir.language,
            lineno: lineOf(sf, decl.getStart(sf)),
            end_lineno: lineOf(sf, decl.getEnd()),
            parent: null,
            enclosing_class: null,
            is_async: false,
            exported,
            params: [],
            returns: decl.type ? decl.type.getText(sf) : null,
            hashes: { value: sha16(stripCommentsAndWs(ts, valText)) },
          });
        }
        if (init) visitNode(init);
      }
      return;
    }

    // Call & New expressions
    if (ts.isCallExpression(node) || ts.isNewExpression(node)) {
      const lineno = lineOf(sf, node.getStart(sf));
      const curScope = scopeStack[scopeStack.length - 1];
      const curClass = classStack.length ? classStack[classStack.length - 1] : null;
      const args = node.arguments || [];

      // Dynamic import() or require(non-literal)
      if (ts.isCallExpression(node) && node.expression.kind === ts.SyntaxKind.ImportKeyword) {
        const arg0 = args[0];
        const lit = extractStringLiteral(ts, arg0);
        if (lit !== null) {
          ir.imports.push({
            source: lit,
            resolved_module: resolveModuleSpecifier(lit),
            level: lit.startsWith(".") ? 1 : 0,
            names: [["*", null]],
            lineno,
            local: scopeStack.length > 1,
            import_kind: "dynamic_import_literal",
          });
        } else {
          ir.unresolved.push({
            path: relPath,
            line: lineno,
            expression: node.getText(sf).slice(0, 120),
            category: "dynamic_import",
            reason: "dynamic import() target is not a string literal",
            enclosing: curScope,
            candidates: [],
            blocking: true,
          });
        }
        args.forEach(visitNode);
        return;
      }

      const calleeInfo = extractCalleeParts(ts, node.expression);
      if (calleeInfo.bracketDynamic) {
        ir.unresolved.push({
          path: relPath,
          line: lineno,
          expression: node.expression.getText(sf).slice(0, 120),
          category: "dynamic_dispatch",
          reason: "computed bracket member call is dynamic",
          enclosing: curScope,
          candidates: [],
          blocking: true,
        });
      } else if (calleeInfo.parts.length === 1 && ["eval", "Function"].includes(calleeInfo.parts[0])) {
        ir.unresolved.push({
          path: relPath,
          line: lineno,
          expression: node.expression.getText(sf).slice(0, 120),
          category: "dynamic_code",
          reason: `dynamic evaluation via ${calleeInfo.parts[0]}`,
          enclosing: curScope,
          candidates: [],
          blocking: true,
        });
      } else if (calleeInfo.parts.length === 1 && calleeInfo.parts[0] === "require") {
        const lit = extractStringLiteral(ts, args[0]);
        if (lit !== null) {
          ir.imports.push({
            source: lit,
            resolved_module: resolveModuleSpecifier(lit),
            level: lit.startsWith(".") ? 1 : 0,
            names: [["*", null]],
            lineno,
            local: scopeStack.length > 1,
            import_kind: "commonjs_require",
          });
        } else {
          ir.unresolved.push({
            path: relPath,
            line: lineno,
            expression: node.getText(sf).slice(0, 120),
            category: "dynamic_import",
            reason: "dynamic require() target is not a string literal",
            enclosing: curScope,
            candidates: [],
            blocking: true,
          });
        }
      } else if (calleeInfo.parts.length === 1 && ["Proxy"].includes(calleeInfo.parts[0])) {
        ir.unresolved.push({
          path: relPath,
          line: lineno,
          expression: node.expression.getText(sf).slice(0, 120),
          category: "dynamic_dispatch",
          reason: "runtime Proxy interception",
          enclosing: curScope,
          candidates: [],
          blocking: true,
        });
      } else if (calleeInfo.parts.length || (calleeInfo.chainedCall && calleeInfo.chainedCall.receiver.length)) {
        const posStrings = [];
        for (const a of args) {
          const s = extractStringLiteral(ts, a);
          if (s !== null) posStrings.push(s);
        }
        // Detect EventBus constructor namespace
        if (
          ts.isNewExpression(node) &&
          calleeInfo.parts.length === 1 &&
          ["EventBus", "Bus", "EventEmitter"].includes(calleeInfo.parts[0]) &&
          node.parent &&
          ts.isVariableDeclaration(node.parent) &&
          ts.isIdentifier(node.parent.name)
        ) {
          let ns = "";
          if (args[0] && ts.isObjectLiteralExpression(args[0])) {
            for (const p of args[0].properties) {
              if (ts.isPropertyAssignment(p) && ["namespace", "env", "service"].includes(p.name.getText(sf))) {
                const nsv = extractStringLiteral(ts, p.initializer);
                if (nsv) ns = nsv;
              }
            }
          }
          if (ns) ir.event_namespaces[node.parent.name.text] = ns;
        }
        // Detect TS/JS event publish / subscribe calls
        const evHead = calleeInfo.parts[0];
        const evTail = calleeInfo.parts[calleeInfo.parts.length - 1];
        const kwStrings = {};
        if (["bus", "eventBus", "events", "emitter", "publisher", "producer"].includes(evHead) &&
            ["publish", "emit", "subscribe", "on"].includes(evTail)) {
          for (const extraArg of args.slice(1)) {
            if (extraArg && ts.isObjectLiteralExpression(extraArg)) {
              for (const p of extraArg.properties) {
                if (ts.isPropertyAssignment(p) && ["namespace", "env", "service"].includes(p.name.getText(sf))) {
                  const nsv = extractStringLiteral(ts, p.initializer);
                  if (nsv) kwStrings[p.name.getText(sf)] = nsv;
                }
              }
            }
          }
        }
        // Detect HTTP fetch/axios/client hint (or axios.create baseURL prefix)
        let httpHint = {};
        const head = calleeInfo.parts[0];
        const tail = calleeInfo.parts[calleeInfo.parts.length - 1];
        if (head === "fetch" && calleeInfo.parts.length === 1) {
          const urlLit = extractStringLiteral(ts, args[0]);
          let method = "GET";
          if (args[1] && ts.isObjectLiteralExpression(args[1])) {
            for (const p of args[1].properties) {
              if (ts.isPropertyAssignment(p) && p.name.getText(sf) === "method") {
                const mv = extractStringLiteral(ts, p.initializer);
                if (mv) method = mv.toUpperCase();
              }
            }
          }
          httpHint = urlLit !== null ? { kind: "fetch", method, url: urlLit } : { kind: "fetch", dynamic: true };
        } else if (
          ["axios", "apiClient", "http", "client"].includes(head) &&
          ["get", "post", "put", "patch", "delete"].includes(tail)
        ) {
          const urlLit = extractStringLiteral(ts, args[0]);
          httpHint = urlLit !== null
            ? { kind: head, method: tail.toUpperCase(), url: urlLit }
            : { kind: head, dynamic: true };
        }

        const effectiveParts = calleeInfo.parts.length
          ? calleeInfo.parts
          : calleeInfo.chainedCall.tail;

        const checkerTarget = resolveCallViaChecker(ts, checker, sf, node, calleeInfo);

        ir.calls.push({
          enclosing: curScope,
          enclosing_class: curClass,
          parts: effectiveParts,
          lineno,
          local_names: Array.from(localsStack[localsStack.length - 1]).sort(),
          positional_strings: posStrings,
          n_args: args.length,
          keywords: [],
          outer_locals: [],
          receiver_call: calleeInfo.chainedCall ? calleeInfo.chainedCall.receiver : [],
          conditional_targets: [],
          kw_strings: kwStrings,
          http_hint: httpHint,
          resolved_target: checkerTarget || {},
        });
      }

      if (ts.isCallExpression(node) && ["describe", "it", "test"].includes(calleeInfo.parts[0] || "") && calleeInfo.parts.length === 1) {
        const title = extractStringLiteral(ts, args[0]);
        if (isTest && title && ["it", "test"].includes(calleeInfo.parts[0])) {
          const safeName = title.replace(/[^a-zA-Z0-9_]+/g, "_").replace(/^_+|_+$/g, "") || `test_${lineno}`;
          const tqn = `${modName}.${safeName}`;
          addSymbol({
            qualname: tqn,
            name: safeName,
            kind: "test",
            language: ir.language,
            lineno,
            end_lineno: lineOf(sf, node.getEnd()),
            parent: null,
            enclosing_class: null,
            is_async: false,
            exported: false,
            params: [],
            returns: null,
            hashes: { body: sha16(stripCommentsAndWs(ts, node.getText(sf))) },
            bases: [],
            members: [],
          });
          // Drop wrapper call record on the line before entering test callback
          ir.calls = ir.calls.filter((c) => !(c.lineno === lineno && c.parts.length === 1 && c.parts[0] === calleeInfo.parts[0]));
          scopeStack.push(tqn);
          args.forEach(visitNode);
          scopeStack.pop();
          return;
        }
        if (isTest) {
          ir.calls = ir.calls.filter((c) => !(c.lineno === lineno && c.parts.length === 1 && c.parts[0] === "describe"));
        }
      }
    }

    // Inline ArrowFunction / FunctionExpression callbacks: push parameter & inner locals
    // without changing the enclosing named symbol scope.
    if (ts.isArrowFunction(node) || ts.isFunctionExpression(node)) {
      const paramNames = collectParamNames(ts, node.parameters);
      if (ts.isFunctionExpression(node) && node.name) paramNames.push(node.name.text);
      const outer = new Set(localsStack[localsStack.length - 1]);
      const sc = node.body ? collectScopeBindings(ts, node.body, paramNames) : { locals: paramNames };
      localsStack.push(new Set([...outer, ...sc.locals]));
      if (node.body) visitNode(node.body);
      localsStack.pop();
      return;
    }

    // Property access reads (e.g. process.env.API_KEY or obj.prop)
    if (ts.isPropertyAccessExpression(node) || ts.isPropertyAccessChain(node)) {
      const r = extractCalleeParts(ts, node);
      if (r.parts.length === 3 && r.parts[0] === "process" && r.parts[1] === "env") {
        ir.env_reads.push({
          key: r.parts[2],
          enclosing: scopeStack[scopeStack.length - 1],
          lineno: lineOf(sf, node.getStart(sf)),
        });
      }
    }

    ts.forEachChild(node, visitNode);
  }

  ts.forEachChild(sf, visitNode);
  return ir;
}

function main() {
  const inputRaw = readAllStdin();
  const req = JSON.parse(inputRaw);
  const ts = loadTs();
  const files = req.files || {};
  const targets = req.targets || [];
  const tsconfig = req.tsconfig || {};
  const maxOutputBytes = req.maxOutputBytes || 8 * 1024 * 1024;

  const compilerOpts = {
    allowJs: true,
    checkJs: false,
    noEmit: true,
    target: ts.ScriptTarget.ESNext,
    module: ts.ModuleKind.ESNext,
    moduleResolution: ts.ModuleResolutionKind.Bundler,
    baseUrl: tsconfig.baseUrl ? `/repo/${normalizeVirtual(tsconfig.baseUrl)}` : "/repo",
    paths: tsconfig.paths || undefined,
    skipLibCheck: true,
    noResolve: false,
  };

  const host = createVirtualHost(ts, files);
  const rootNames = Object.keys(files).map((rel) => `/repo/${normalizeVirtual(rel)}`);
  const program = ts.createProgram(rootNames, compilerOpts, host);
  program.__host = host;
  const checker = program.getTypeChecker();

  const modules = [];
  for (const target of targets) {
    const vpath = `/repo/${normalizeVirtual(target.path)}`;
    const sf = program.getSourceFile(vpath);
    if (!sf) {
      modules.push({
        path: target.path,
        module: target.module,
        language: target.language || "typescript",
        status: "parse_error",
        content_hash: target.contentHash || "",
        error: "source file not loaded by TypeScript compiler host",
      });
      continue;
    }
    modules.push(processSourceFile(ts, sf, target, checker, program));
  }

  const out = JSON.stringify({
    schemaVersion: 1,
    tsVersion: ts.version,
    modules,
  });
  if (Buffer.byteLength(out, "utf8") > maxOutputBytes) {
    process.stderr.write(`TS backend output exceeded budget ${maxOutputBytes} bytes\n`);
    process.exit(2);
  }
  process.stdout.write(out);
}

main();
