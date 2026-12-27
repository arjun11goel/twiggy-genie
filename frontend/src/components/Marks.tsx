import type { CartLine } from "../types";

const LABELS = { veg: "Vegetarian", egg: "Contains egg", nonveg: "Non-vegetarian" };

/** The square mark printed on food packaging in India. */
export function VegMark({ type }: { type: CartLine["veg_type"] }) {
  return <span className={`veg-mark ${type}`} role="img" aria-label={LABELS[type]} title={LABELS[type]} />;
}

export function Spice({ level }: { level: number }) {
  if (!level) return null;
  return (
    <span className="spice" role="img" aria-label={`Spice level ${level} of 5`} title={`Spice level ${level} of 5`}>
      {Array.from({ length: 5 }, (_, i) => (
        <i key={i} className={i < level ? "on" : ""} />
      ))}
    </span>
  );
}

export function Logo() {
  return (
    <span className="logo">
      <img src="/favicon.svg" alt="" width="34" height="34" />
      Twiggy Genie
    </span>
  );
}
