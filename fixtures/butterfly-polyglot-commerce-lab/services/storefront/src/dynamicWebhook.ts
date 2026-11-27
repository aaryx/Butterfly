export function dispatchDynamicWebhook(targetUrl: string) {
  return fetch(targetUrl, { method: "POST" });
}

