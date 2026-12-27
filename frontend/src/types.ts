export type Diet = "veg" | "jain" | "eggetarian" | "nonveg";
export type OrderStatus =
  | "PLACED"
  | "ACCEPTED"
  | "PREPARING"
  | "OUT_FOR_DELIVERY"
  | "DELIVERED"
  | "CANCELLED";

export interface Profile {
  diet: Diet;
  allergens: string[];
  budget: number | null;
  city: string;
  address: string;
  lat?: number | null;
  lng?: number | null;
}

export interface User {
  id: string;
  name: string;
  email: string | null;
  profile: Profile;
}

export interface CartLine {
  dish_id: string;
  name: string;
  veg_type: "veg" | "egg" | "nonveg";
  spice_level: number;
  quantity: number;
  unit_price: number;
  line_total: number;
}

export interface Cart {
  restaurant_name: string | null;
  items: CartLine[];
  item_count: number;
  total: number;
  eta_minutes: number | null;
  budget: number | null;
  over_budget: boolean;
  notices: string[];
}

export interface Preview {
  confirmation_id: string;
  expires_at: string;
  cart: Cart;
  delivery_address: string;
  needs_second_confirmation: boolean;
  confirmation_reasons: string[];
}

export interface Order {
  order_id: string;
  status: OrderStatus;
  restaurant_name: string;
  items: { dish_id: string; name: string; unit_price: number; quantity: number }[];
  total: number;
  eta_minutes: number;
  delivery_address: string;
  can_cancel: boolean;
}

export type ChatEvent =
  | { type: "token"; text: string }
  | { type: "tool_start"; id: number; name: string; args: Record<string, unknown> }
  | { type: "tool_end"; id: number; name: string; ok: boolean; summary: string; ms: number }
  | { type: "cart"; cart: Cart }
  | { type: "preview"; preview: Preview }
  | { type: "order"; order: Order }
  | { type: "error"; message: string }
  | { type: "done"; stats: { model: string; tool_calls: number; latency_ms: number } };

export interface ToolCall {
  id: number;
  name: string;
  args: Record<string, unknown>;
  ok?: boolean;
  summary?: string;
  ms?: number;
}

export interface Message {
  key: string;
  role: "user" | "assistant" | "update";
  text: string;
  tools: ToolCall[];
  preview?: Preview;
  order?: Order;
  pending?: boolean;
}
