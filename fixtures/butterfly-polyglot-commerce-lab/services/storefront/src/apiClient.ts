import { BILLING_API_URL } from "./config";

export async function submitCharge(orderId: string, amount: number, currency: string = "USD") {
  if (amount <= 0) {
    throw new Error("amount must be positive");
  }
  return fetch(`${BILLING_API_URL}/v1/charges`, { method: "POST" });
}

export async function submitExplicitBillingCharge(orderId: string, amount: number) {
  return fetch("https://billing.internal/v1/charges", { method: "POST" });
}

export function onPaymentSettled(handler: () => void): void {
  eventBus.on("payment.settled", handler, { namespace: "prod" });
}

