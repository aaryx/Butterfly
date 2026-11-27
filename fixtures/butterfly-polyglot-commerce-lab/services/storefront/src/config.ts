export const BILLING_API_URL = process.env.BILLING_API_URL || "https://billing.internal";
export const BILLING_TIMEOUT_MS = Number(process.env.BILLING_TIMEOUT_SECONDS || "15") * 1000;

