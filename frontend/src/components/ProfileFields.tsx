import { useState } from "react";

import type { Diet, Profile } from "../types";

const CITIES = ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"];
const DIETS: [Diet, string][] = [
  ["veg", "Vegetarian"],
  ["jain", "Jain"],
  ["eggetarian", "Vegetarian with egg"],
  ["nonveg", "Non-vegetarian"],
];
const ALLERGENS = [
  ["peanut", "Peanut"],
  ["tree_nut", "Tree nuts"],
  ["dairy", "Dairy"],
  ["gluten", "Gluten"],
  ["soy", "Soy"],
  ["egg", "Egg"],
  ["shellfish", "Shellfish"],
  ["fish", "Fish"],
];

export const EMPTY_PROFILE: Profile = { diet: "veg", allergens: [], budget: 500, city: "Bengaluru", address: "" };

export function ProfileFields({ value, onChange }: { value: Profile; onChange: (profile: Profile) => void }) {
  const [note, setNote] = useState("");
  const set = (change: Partial<Profile>) => onChange({ ...value, ...change });

  const locate = () => {
    if (!navigator.geolocation) return setNote("This browser cannot share a location.");
    setNote("Finding you");
    navigator.geolocation.getCurrentPosition(
      ({ coords }) => {
        set({ lat: coords.latitude, lng: coords.longitude });
        setNote("Location saved. Delivery times will use it.");
      },
      () => setNote("Location is blocked. Delivery times will use the city centre."),
    );
  };

  return (
    <>
      <fieldset>
        <legend>Diet</legend>
        <div className="choices">
          {DIETS.map(([diet, label]) => (
            <label key={diet} className="choice">
              <input type="radio" name="diet" checked={value.diet === diet} onChange={() => set({ diet })} />
              <span>{label}</span>
            </label>
          ))}
        </div>
      </fieldset>
      <fieldset>
        <legend>Allergens to keep out of every order</legend>
        <div className="choices">
          {ALLERGENS.map(([tag, label]) => (
            <label key={tag} className="choice">
              <input
                type="checkbox"
                checked={value.allergens.includes(tag)}
                onChange={(e) =>
                  set({
                    allergens: e.target.checked
                      ? [...value.allergens, tag]
                      : value.allergens.filter((a) => a !== tag),
                  })
                }
              />
              <span>{label}</span>
            </label>
          ))}
        </div>
      </fieldset>
      <div className="row">
        <label>
          City
          <select value={value.city} onChange={(e) => set({ city: e.target.value, lat: null, lng: null })}>
            {CITIES.map((city) => (
              <option key={city}>{city}</option>
            ))}
          </select>
        </label>
        <label>
          Budget per order (₹)
          <input
            type="number"
            min={1}
            max={100000}
            value={value.budget ?? ""}
            onChange={(e) => set({ budget: e.target.value ? Number(e.target.value) : null })}
          />
        </label>
      </div>
      <label>
        Delivery address
        <input
          required
          maxLength={300}
          autoComplete="street-address"
          value={value.address}
          onChange={(e) => set({ address: e.target.value })}
        />
      </label>
      <p className="hint">
        <button type="button" className="link" onClick={locate}>
          Use my current location
        </button>{" "}
        {note || "for more accurate delivery times"}
      </p>
    </>
  );
}
