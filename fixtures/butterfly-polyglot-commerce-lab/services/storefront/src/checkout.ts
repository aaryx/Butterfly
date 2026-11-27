import { onPaymentSettled, submitExplicitBillingCharge } from "./apiClient";

export class CheckoutCoordinator {
  run(orderId: string, amount: number) {
    onPaymentSettled(() => undefined);
    return submitExplicitBillingCharge(orderId, amount);
  }
}

export default function runCheckout(orderId: string, amount: number) {
  return new CheckoutCoordinator().run(orderId, amount);
}

