import { CheckoutCoordinator } from "../src";

export function testCheckoutRuns(): void {
  new CheckoutCoordinator().run("ord-1", 25);
}

