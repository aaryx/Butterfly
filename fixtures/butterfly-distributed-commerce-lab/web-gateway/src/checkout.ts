export function submitCheckout(userId: string): Promise<Response> {
  return fetch("http://orders/orders", { method: "POST" });
}

