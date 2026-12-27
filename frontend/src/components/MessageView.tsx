import { rupees } from "../api";
import type { Message, Order, OrderStatus, Preview, ToolCall } from "../types";

const TOOL_LABELS: Record<string, string> = {
  search_restaurants: "Searched restaurants",
  get_menu: "Read a menu",
  add_to_cart: "Changed the cart",
  view_cart: "Checked the cart",
  preview_order: "Prepared the summary",
  place_order: "Sent the order",
  track_order: "Checked the order",
  cancel_order: "Cancelled the order",
};

export const STATUS_LABELS: Record<OrderStatus, string> = {
  PLACED: "Placed",
  ACCEPTED: "Accepted",
  PREPARING: "Preparing",
  OUT_FOR_DELIVERY: "On the way",
  DELIVERED: "Delivered",
  CANCELLED: "Cancelled",
};
const STEPS: OrderStatus[] = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"];

function argsText(args: Record<string, unknown>) {
  return Object.entries(args)
    .filter(([, v]) => v !== null && v !== "" && v !== false)
    .map(([k, v]) => `${k}: ${Array.isArray(v) ? v.join(", ") : v}`)
    .join(", ");
}

function ToolTrace({ tools }: { tools: ToolCall[] }) {
  const running = tools.some((t) => t.ok === undefined);
  return (
    <details className="trace" open={running || undefined}>
      <summary>{running ? "Working" : `${tools.length} step${tools.length > 1 ? "s" : ""}`}</summary>
      <ol>
        {tools.map((tool) => (
          <li key={tool.id} className={tool.ok === false ? "refused" : ""}>
            <b>{tool.ok === false ? `Refused: ${tool.name}` : (TOOL_LABELS[tool.name] ?? tool.name)}</b>
            {tool.ms !== undefined && <span className="ms">{tool.ms} ms</span>}
            {tool.summary && <div>{tool.summary}</div>}
            <code>
              {tool.name}({argsText(tool.args)})
            </code>
          </li>
        ))}
      </ol>
    </details>
  );
}

function PreviewCard({ preview, live, onSend }: { preview: Preview; live: boolean; onSend: (text: string) => void }) {
  const { cart } = preview;
  return (
    <div className="card">
      <h3>{cart.restaurant_name}</h3>
      <ul>
        {cart.items.map((i) => (
          <li key={i.dish_id}>
            <span>
              {i.quantity} × {i.name}
            </span>
            <span>{rupees(i.line_total)}</span>
          </li>
        ))}
        <li className="total">
          <span>Total</span>
          <span>{rupees(cart.total)}</span>
        </li>
      </ul>
      <p>
        To {preview.delivery_address}, in about {cart.eta_minutes} minutes
      </p>
      {live && (
        <div className="actions">
          <button className="primary" onClick={() => onSend("Yes")}>
            Yes, place order
          </button>
          <button onClick={() => onSend("No")}>Not yet</button>
        </div>
      )}
    </div>
  );
}

function OrderCard({ order, onCancel }: { order: Order; onCancel: (orderId: string) => void }) {
  const reached = STEPS.indexOf(order.status);
  return (
    <div className="card order">
      <h3>
        {order.restaurant_name} <span>{rupees(order.total)}</span>
      </h3>
      <p>{order.items.map((i) => `${i.quantity} × ${i.name}`).join(", ")}</p>
      {order.status === "CANCELLED" ? (
        <p className="error">This order was cancelled.</p>
      ) : (
        <ol className="progress" aria-label={`Order status: ${STATUS_LABELS[order.status]}`}>
          {STEPS.map((step, i) => (
            <li key={step} className={i < reached ? "past" : i === reached ? "now" : ""}>
              {STATUS_LABELS[step]}
            </li>
          ))}
        </ol>
      )}
      {order.can_cancel && <button onClick={() => onCancel(order.order_id)}>Cancel order</button>}
    </div>
  );
}

interface Props {
  message: Message;
  latest: boolean;
  onSend: (text: string) => void;
  onCancel: (orderId: string) => void;
}

export function MessageView({ message, latest, onSend, onCancel }: Props) {
  if (message.role === "update") return <p className="update">{message.text}</p>;
  if (message.role === "user") return <p className="bubble user">{message.text}</p>;
  return (
    <div className="reply">
      {message.tools.length > 0 && <ToolTrace tools={message.tools} />}
      {message.preview && (
        <PreviewCard preview={message.preview} live={latest && !message.pending} onSend={onSend} />
      )}
      {message.text ? (
        <p className="bubble">{message.text}</p>
      ) : (
        message.pending && (
          <p className="bubble typing" role="status">
            Genie is looking
          </p>
        )
      )}
      {message.order && <OrderCard order={message.order} onCancel={onCancel} />}
    </div>
  );
}
