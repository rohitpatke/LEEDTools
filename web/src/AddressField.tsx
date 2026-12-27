import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import { Failure, suggest, type Suggestion } from "./api";
import { plural } from "./format";

type Props = {
  text: string;
  chosen: boolean;
  invalid: boolean;
  onType: (text: string) => void;
  onChoose: (suggestion: Suggestion) => void;
};

/** An editable combobox with a list of suggestions, after the ARIA Authoring Practices. */
export function AddressField({ text, chosen, invalid, onType, onChoose }: Props) {
  const [found, setFound] = useState<Suggestion[]>([]);
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const [note, setNote] = useState("");
  const input = useRef<HTMLInputElement>(null);
  const list = useRef<HTMLUListElement>(null);
  const query = text.trim();

  useEffect(() => {
    if (chosen || query.length < 3) {
      setFound([]);
      setOpen(false);
      setNote("");
      return;
    }
    const abort = new AbortController();
    const timer = setTimeout(async () => {
      try {
        const next = await suggest(query, abort.signal);
        if (abort.signal.aborted) return;
        setFound(next);
        setActive(-1);
        // The person may have moved on while the list was loading.
        setOpen(next.length > 0 && document.activeElement === input.current);
        setNote(next.length ? "" : "No suggestions yet. Keep typing, or check the spelling.");
      } catch (error) {
        if (abort.signal.aborted) return;
        setFound([]);
        setOpen(false);
        setNote(
          error instanceof Failure && error.problem.code === "rate_limited"
            ? "Suggestions are paused for a minute. You can still type the full address."
            : "Suggestions aren't available right now. You can still type the full address.",
        );
      }
    }, 250);
    return () => {
      clearTimeout(timer);
      abort.abort();
    };
  }, [query, chosen]);

  useEffect(() => {
    list.current?.children[active]?.scrollIntoView({ block: "nearest" });
  }, [active]);

  function choose(suggestion: Suggestion) {
    onChoose(suggestion);
    setOpen(false);
    setActive(-1);
  }

  function onKeyDown(event: KeyboardEvent) {
    const last = found.length - 1;
    const picked = open ? found[active] : undefined;
    if (event.key === "ArrowDown" && found.length) {
      setOpen(true);
      if (!event.altKey) setActive(active >= last ? 0 : active + 1);
    } else if (event.key === "ArrowUp" && found.length) {
      setOpen(!event.altKey);
      if (!event.altKey) setActive(active <= 0 ? last : active - 1);
    } else if (event.key === "Enter" && picked) {
      choose(picked);
    } else if (event.key === "Escape" && open) {
      setOpen(false);
      setActive(-1);
    } else {
      if (!["Shift", "Control", "Alt", "Meta"].includes(event.key)) setActive(-1);
      return;
    }
    event.preventDefault();
  }

  return (
    <div className="field">
      <label htmlFor="address">New York City address</label>
      <p className="hint" id="address-hint">
        House number and street, for example 120 Broadway, Manhattan
      </p>
      <div className="combo">
        <input
          ref={input}
          id="address"
          type="text"
          role="combobox"
          autoComplete="off"
          spellCheck={false}
          maxLength={150}
          required
          value={text}
          aria-autocomplete="list"
          aria-expanded={open}
          aria-controls="address-list"
          aria-activedescendant={open && active >= 0 ? `address-${active}` : undefined}
          aria-describedby={`address-hint${invalid ? " problem" : ""}`}
          aria-invalid={invalid || undefined}
          onChange={(event) => onType(event.target.value)}
          onKeyDown={onKeyDown}
          onBlur={() => setOpen(false)}
        />
        <ul
          id="address-list"
          role="listbox"
          aria-label="Matching addresses"
          hidden={!open}
          ref={list}
        >
          {found.map((item, i) => (
            <li
              key={item.place_id}
              id={`address-${i}`}
              role="option"
              aria-selected={i === active}
              // Keeps focus in the text box, so the list stays open until the click lands.
              onMouseDown={(event) => event.preventDefault()}
              onClick={() => choose(item)}
            >
              {item.label}
            </li>
          ))}
        </ul>
      </div>
      {note && <p className="hint">{note}</p>}
      <p className="sr-only" role="status">
        {open
          ? `${plural(found.length, "suggestion")}. Use the up and down arrows to choose.`
          : note}
      </p>
    </div>
  );
}
