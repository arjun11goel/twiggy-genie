import { rupees } from "../api";
import type { Cart } from "../types";
import { Spice, VegMark } from "./Marks";

interface Props {
  cart: Cart | null;
  busy: boolean;
  onQuantity: (dishId: string, quantity: number) => void;
  onCheckout: () => void;
}

/** The live cart, drawn as a restaurant bill. */
export function Bill({ cart, busy, onQuantity, onCheckout }: Props) {
  if (!cart?.items.length) {
    return (
      <div className="bill empty">
        <h2>Your cart</h2>
        <p>Nothing here yet. Ask Genie for a dish and it will show up on this bill.</p>
      </div>
    );
  }
  return (
    <div className="bill">
      <h2>{cart.restaurant_name}</h2>
      <ul>
        {cart.items.map((item) => (
          <li key={item.dish_id}>
            <VegMark type={item.veg_type} />
            <div className="dish">
              {item.name}
              <Spice level={item.spice_level} />
            </div>
            <strong>{rupees(item.line_total)}</strong>
            <div className="stepper">
              <button
                aria-label={item.quantity === 1 ? `Remove ${item.name}` : `One less ${item.name}`}
                disabled={busy}
                onClick={() => onQuantity(item.dish_id, item.quantity - 1)}
              >
                −
              </button>
              <span aria-label="Quantity">{item.quantity}</span>
              <button
                aria-label={`One more ${item.name}`}
                disabled={busy || item.quantity >= 50}
                onClick={() => onQuantity(item.dish_id, item.quantity + 1)}
              >
                +
              </button>
            </div>
          </li>
        ))}
      </ul>
      <dl>
        <div>
          <dt>Delivery</dt>
          <dd>about {cart.eta_minutes} min</dd>
        </div>
        {cart.budget && (
          <div className={cart.over_budget ? "over" : ""}>
            <dt>{cart.over_budget ? "Over your budget by" : "Left in your budget"}</dt>
            <dd>{rupees(Math.abs(cart.budget - cart.total))}</dd>
          </div>
        )}
        <div className="total">
          <dt>Total</dt>
          <dd>{rupees(cart.total)}</dd>
        </div>
      </dl>
      {cart.notices.map((notice) => (
        <p key={notice} className="error">
          {notice}
        </p>
      ))}
      <button className="primary" disabled={busy} onClick={onCheckout}>
        Review order
      </button>
    </div>
  );
}
