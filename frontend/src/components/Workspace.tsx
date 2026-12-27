import { type FormEvent, useCallback, useEffect, useRef, useState } from "react";

import { api, rupees, streamChat } from "../api";
import { canListen, canSpeak, speak, stopSpeaking, useListening } from "../speech";
import type { Cart, ChatEvent, Message, Order, OrderStatus, User } from "../types";
import { Bill } from "./Bill";
import { ConnectDialog, ProfileDialog } from "./Dialogs";
import { Logo } from "./Marks";
import { MessageView } from "./MessageView";

const UPDATES: Partial<Record<OrderStatus, (o: Order) => string>> = {
  ACCEPTED: (o) => `${o.restaurant_name} accepted your order.`,
  PREPARING: (o) => `${o.restaurant_name} is preparing your food.`,
  OUT_FOR_DELIVERY: () => "Your order is on the way.",
  DELIVERED: () => "Your order has been delivered. Enjoy your meal!",
  CANCELLED: () => "Your order was cancelled.",
};

const isActive = (order: Order) => order.status !== "DELIVERED" && order.status !== "CANCELLED";
const newKey = () => crypto.randomUUID();

/** Fold a stream event into the assistant message it belongs to. */
function applyEvent(message: Message, event: ChatEvent): Message {
  switch (event.type) {
    case "token":
      return { ...message, text: message.text + event.text };
    case "tool_start":
      return { ...message, tools: [...message.tools, { id: event.id, name: event.name, args: event.args }] };
    case "tool_end":
      return {
        ...message,
        tools: message.tools.map((t) =>
          t.id === event.id ? { ...t, ok: event.ok, summary: event.summary, ms: event.ms } : t,
        ),
      };
    case "preview":
      return { ...message, preview: event.preview };
    case "order":
      return { ...message, order: event.order };
    case "error":
      return { ...message, text: event.message, pending: false };
    case "done":
      return { ...message, pending: false };
    default:
      return message;
  }
}

const emptyReply = (): Message => ({ key: newKey(), role: "assistant", text: "", tools: [] });

export function Workspace({ user, onUser }: { user: User; onUser: (user: User | null) => void }) {
  const [messages, setMessages] = useState<Message[]>([]);
  const [cart, setCart] = useState<Cart | null>(null);
  const [suggestions, setSuggestions] = useState<string[]>([]);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [dialog, setDialog] = useState<"profile" | "connect" | null>(null);
  const [billOpen, setBillOpen] = useState(false);
  const [voice, setVoice] = useState(false);
  const [trackedId, setTrackedId] = useState<string | null>(null);
  const bottom = useRef<HTMLDivElement>(null);
  const sending = useRef(false);

  const loadSuggestions = useCallback(
    () => api<{ prompts: string[] }>("/suggestions").then((r) => setSuggestions(r.prompts), () => {}),
    [],
  );

  useEffect(() => {
    let current = true;
    const failed = () => setNotice("Some of your data did not load. Reload the page to try again.");
    api<Cart>("/cart").then((c) => current && setCart(c), failed);
    loadSuggestions();
    Promise.all([
      api<{ role: "user" | "assistant"; content: string; events: ChatEvent[] }[]>("/chat/history"),
      api<Order[]>("/orders"),
    ]).then(([history, orders]) => {
      if (!current) return;
      const latest = new Map(orders.map((o) => [o.order_id, o]));
      setMessages(
        history.map((m) => {
          const message = m.events.reduce(applyEvent, { ...emptyReply(), role: m.role, text: m.content });
          const order = message.order && latest.get(message.order.order_id);
          return order ? { ...message, order } : message;
        }),
      );
      if (orders[0] && isActive(orders[0])) setTrackedId(orders[0].order_id);
    }, failed);
    return () => {
      current = false;
    };
  }, [loadSuggestions]);

  useEffect(() => {
    bottom.current?.scrollIntoView({ block: "end" });
  }, [messages]);

  // Order updates arrive over server-sent events and are posted into the chat.
  useEffect(() => {
    if (!trackedId) return;
    const source = new EventSource(`/api/orders/${trackedId}/events`);
    let previous: OrderStatus | null = null;
    source.onmessage = ({ data }) => {
      const order: Order = JSON.parse(data);
      const text = previous && previous !== order.status ? UPDATES[order.status]?.(order) : undefined;
      previous = order.status;
      setMessages((all) => {
        const updated = all.map((m) => (m.order?.order_id === order.order_id ? { ...m, order } : m));
        return text ? [...updated, { ...emptyReply(), role: "update", text }] : updated;
      });
      if (!isActive(order)) {
        source.close();
        setTrackedId(null);
        loadSuggestions();
      }
    };
    return () => source.close();
  }, [trackedId, loadSuggestions]);

  const send = useCallback(
    async (text: string) => {
      const message = text.trim();
      if (!message || sending.current) return;
      sending.current = true;
      setBusy(true);
      setNotice("");
      setDraft("");
      stopSpeaking();
      const reply: Message = { ...emptyReply(), pending: true };
      setMessages((all) => [...all, { ...emptyReply(), role: "user", text: message }, reply]);
      const update = (event: ChatEvent) =>
        setMessages((all) => all.map((m) => (m.key === reply.key ? applyEvent(m, event) : m)));
      let spoken = "";
      let finished = false;
      try {
        await streamChat(message, (event) => {
          if (event.type === "cart") setCart(event.cart);
          if (event.type === "token") spoken += event.text;
          if (event.type === "order" && isActive(event.order)) setTrackedId(event.order.order_id);
          if (event.type === "done" || event.type === "error") finished = true;
          update(event);
        });
        if (!finished) throw new Error("The connection dropped. Check your cart, then send the message again.");
        if (voice) speak(spoken);
      } catch (e) {
        update({ type: "error", message: (e as Error).message });
      } finally {
        sending.current = false;
        setBusy(false);
      }
    },
    [voice],
  );

  const { listening, toggle } = useListening(
    useCallback(
      (text: string, final: boolean) => {
        setDraft(text);
        if (final) send(text);
      },
      [send],
    ),
    setNotice,
  );

  const run = async (action: () => Promise<void>) => {
    setNotice("");
    setBusy(true);
    try {
      await action();
    } catch (e) {
      setNotice((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const changeQuantity = (dish_id: string, quantity: number) =>
    run(async () => setCart(await api<Cart>("/cart/items", "POST", { dish_id, quantity, mode: "set" })));

  const cancelOrder = (orderId: string) =>
    run(async () => {
      const order = await api<Order>(`/orders/${orderId}/cancel`, "POST");
      setMessages((all) => all.map((m) => (m.order?.order_id === orderId ? { ...m, order } : m)));
    });

  const newChat = () =>
    run(async () => {
      await api("/chat/history", "DELETE");
      setMessages([]);
      loadSuggestions();
    });

  const logout = () =>
    run(async () => {
      await api("/auth/logout", "POST");
      onUser(null);
    });

  const submit = (event: FormEvent) => {
    event.preventDefault();
    send(draft);
  };

  const count = cart?.item_count ?? 0;
  return (
    <div className="app">
      <header className="top">
        <Logo />
        <nav>
          {canSpeak && (
            <button
              aria-pressed={voice}
              onClick={() => {
                stopSpeaking();
                setVoice(!voice);
              }}
            >
              {voice ? "Voice replies on" : "Voice replies off"}
            </button>
          )}
          <button disabled={busy || !messages.length} onClick={newChat}>
            New chat
          </button>
          <button onClick={() => setDialog("connect")}>Connect assistant</button>
          <button onClick={() => setDialog("profile")}>Profile</button>
          <button onClick={logout}>Log out</button>
        </nav>
      </header>

      <main className="chat">
        <div className="messages" aria-live="polite">
          {messages.length === 0 && (
            <div className="welcome">
              <h1>What are you hungry for, {user.name}?</h1>
              <div className="prompts">
                {suggestions.map((prompt) => (
                  <button key={prompt} disabled={busy} onClick={() => send(prompt)}>
                    {prompt}
                  </button>
                ))}
              </div>
            </div>
          )}
          {messages.map((message, i) => (
            <MessageView
              key={message.key}
              message={message}
              latest={i === messages.length - 1}
              onSend={send}
              onCancel={cancelOrder}
            />
          ))}
          <div ref={bottom} />
        </div>
        {notice && (
          <p className="error notice" role="alert">
            {notice}
          </p>
        )}
        <form className="composer" onSubmit={submit}>
          <input
            aria-label="Message to Genie"
            placeholder={listening ? "Listening" : "Type in English or Hinglish"}
            maxLength={1000}
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
          />
          {canListen && (
            <button type="button" className={listening ? "listening" : ""} aria-pressed={listening} onClick={toggle}>
              {listening ? "Stop" : "Speak"}
            </button>
          )}
          <button className="primary" disabled={busy || !draft.trim()}>
            Send
          </button>
        </form>
      </main>

      <aside className={billOpen ? "side open" : "side"} aria-label="Cart">
        <button className="bill-toggle" aria-expanded={billOpen} onClick={() => setBillOpen(!billOpen)}>
          <span>{count ? `${count} in cart` : "Cart is empty"}</span>
          <span>{count ? rupees(cart!.total) : ""}</span>
        </button>
        <Bill
          cart={cart}
          busy={busy}
          onQuantity={changeQuantity}
          onCheckout={() => {
            setBillOpen(false);
            send("Show my cart summary");
          }}
        />
      </aside>

      {dialog === "connect" && <ConnectDialog onClose={() => setDialog(null)} />}
      {dialog === "profile" && (
        <ProfileDialog
          user={user}
          onClose={() => setDialog(null)}
          onSaved={(saved) => {
            onUser(saved);
            setDialog(null);
            loadSuggestions();
            api<Cart>("/cart").then(setCart, () => {});
          }}
        />
      )}
    </div>
  );
}
