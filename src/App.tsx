import { FormEvent, useEffect, useLayoutEffect, useReducer, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { GideonEvent, initialState, NotchState, Phase, reduce } from "./events";
import { useGesture } from "./gestures";
import Mascot, { Mood } from "./Mascot";
import "./App.css";

/** Keep in step with `CLOSED` in `src-tauri/src/notch.rs`. */
const CLOSED = { width: 190, height: 32 };
const OPEN_WIDTH = 480;
/** As long as the slowest transition in `App.css`. */
const OPENING_MS = 480;
const CLOSING_MS = 260;
/** Room below the notch for its bounce. */
const BOUNCE = 24;
const CLOSE_AFTER_MS = 4000;
const CLOSE_AFTER_ERROR_MS = 10000;
const BORED_AFTER_MS = 12000;
/** He loses interest in a cursor that stays still. */
const LOOK_AWAY_AFTER_MS = 4000;
/** He is tiny while he looks around, so smaller steps would only cost power. */
const LOOK_STEPS = 6;
/** His eyes in the closed notch, from its top centre. */
const EYES = { x: -63, y: 19 };

const GREETINGS = ["What now?", "Oh good, you again.", "Go on, impress me.", "You rang?", "What did we forget this time?"];

const LABELS: Record<Phase, string> = {
  idle: "Gideon",
  listening: "Listening",
  thinking: "Thinking",
  speaking: "Speaking",
};

export default function App() {
  const [state, dispatch] = useReducer(reduce, initialState);
  const [draft, setDraft] = useState("");
  const [greeting, setGreeting] = useState(GREETINGS[0]);
  const [hovered, setHovered] = useState(false);
  const [panelHeight, setPanelHeight] = useState(0);
  const areaHeight = useRef(CLOSED.height);
  const inputRef = useRef<HTMLInputElement>(null);
  const clicked = useRef(false);
  const shortcut = useRef(() => {});
  const panelRef = useRef<HTMLDivElement>(null);
  const { open, phase, prompt, status, reply, error, offline, done, due, permission } = state;

  const [bored, setBored] = useState(false);
  const waiting = permission || (phase === "idle" && !prompt && !error);
  const mood = bored ? "bored" : moodFor(state);
  const cursor = useCursor();
  const look = open ? null : cursor;
  const gesture = useGesture({ mood, open, done, watching: look !== null });

  const call = (command: string, args?: Record<string, unknown>) =>
    invoke(command, args).catch((e) => dispatch({ event: "failed", message: String(e) }));

  useEffect(() => {
    const unlisten = listen<GideonEvent>("gideon-event", (e) => {
      if (e.payload.event === "shortcut") shortcut.current();
      else dispatch(e.payload);
    });
    const unlistenHover = listen<boolean>("hover", (e) => setHovered(e.payload));
    // If the agent isn't running yet, it sends the reminders when it starts.
    unlisten.then(() => invoke("app_started")).catch(() => {});
    return () => {
      unlisten.then((stop) => stop());
      unlistenHover.then((stop) => stop());
    };
  }, []);

  useLayoutEffect(() => {
    const panel = panelRef.current!;
    const measure = () => setPanelHeight(panel.offsetHeight);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(panel);
    return () => observer.disconnect();
  }, []);

  // Clicks around the notch go to whatever is behind it. While it moves, its area covers where it was and will be.
  useEffect(() => {
    const setArea = (width: number, height: number) => {
      areaHeight.current = height;
      invoke("set_notch_area", { width, height, open }).catch(() => {});
    };
    const [width, height] = open ? [OPEN_WIDTH, CLOSED.height + panelHeight] : [CLOSED.width, CLOSED.height];
    if (open) setArea(width, Math.max(areaHeight.current, height + BOUNCE));
    const timer = setTimeout(() => setArea(width, height), open ? OPENING_MS : CLOSING_MS);
    return () => clearTimeout(timer);
  }, [open, panelHeight]);

  // A click means they want to type. Waking by voice leaves the keyboard alone.
  useEffect(() => {
    if (open) setGreeting(GREETINGS[Math.floor(Math.random() * GREETINGS.length)]);
    if (open && clicked.current) inputRef.current?.focus();
    clicked.current = false;
  }, [open]);

  // He gets bored when it's their turn and nothing happens.
  useEffect(() => {
    setBored(false);
    if (!open || !waiting || draft) return;
    const timer = setTimeout(() => setBored(true), BORED_AFTER_MS);
    return () => clearTimeout(timer);
  }, [open, !waiting, draft, due.length, permission]);

  // Close once there's nothing left to do, unless someone is reading or typing.
  useEffect(() => {
    if (!open || phase !== "idle" || hovered || draft || due.length || permission) return;
    const timer = setTimeout(
      () => dispatch({ event: "close" }),
      error ? CLOSE_AFTER_ERROR_MS : CLOSE_AFTER_MS,
    );
    return () => clearTimeout(timer);
  }, [open, phase, hovered, draft, reply, error, due.length, permission]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      if (phase !== "idle") stop();
      dispatch({ event: "close" });
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [phase]);

  const stop = () => {
    dispatch({ event: "stop" });
    call("stop_everything");
  };

  const toggle = () => {
    clicked.current = !open;
    dispatch({ event: open ? "close" : "open" });
  };

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const text = draft.trim();
    if (!text) return;
    dispatch({ event: "ask", prompt: text });
    call("send_prompt", { prompt: text });
    setDraft("");
  };

  const handleReminder = (command: "finish_reminder" | "snooze_reminder", id: number) => {
    dispatch({ event: "reminder_handled", id });
    call(command, { id });
  };

  const answer = (id: number, allowed: boolean) => {
    dispatch({ event: "permission", id, question: "" });
    call("answer_permission", { id, allowed });
  };

  // Wakes him, or sends him away while he's listening. It never interrupts what he's doing.
  shortcut.current = () => {
    if (phase === "listening") {
      stop();
      dispatch({ event: "close" });
    } else if (phase === "idle" && !permission) toggleMic();
    else dispatch({ event: "open" });
  };

  const toggleMic = () => {
    if (phase === "listening") {
      dispatch({ event: "stt_state", state: "idle" });
      call("stop_listening");
    } else {
      dispatch({ event: "listen" });
      call("start_listening");
    }
  };

  return (
    <main
      style={{
        width: open ? OPEN_WIDTH : CLOSED.width,
        height: open ? CLOSED.height + panelHeight : CLOSED.height,
      }}
      data-open={open}
      // Clip rather than hide, because focusing the text box would scroll a hidden overflow.
      className="notch relative mx-auto overflow-clip bg-black text-neutral-100"
    >
      <button
        type="button"
        onClick={toggle}
        aria-expanded={open}
        style={{ height: CLOSED.height }}
        className="flex w-full cursor-pointer items-center justify-center text-xs font-medium outline-none focus-visible:underline"
      >
        <span role="status">{phase === "idle" && due.length ? reminderCount(due.length) : permission ? "Can I?" : LABELS[phase]}</span>
      </button>

      <div
        ref={panelRef}
        inert={!open}
        style={{ width: OPEN_WIDTH }}
        className="notch-panel absolute left-1/2 flex -translate-x-1/2 flex-col gap-3 px-5 pb-5 pt-2"
      >
        <div className="flex min-h-24 items-center gap-4">
          <div className="w-[89px] shrink-0" />
          <div className="flex min-w-0 flex-1 flex-col gap-2">
            {phase !== "listening" && !prompt && !error && (
              <p className="text-[15px]">{due.length ? "Don't shoot the messenger. You asked for this." : greeting}</p>
            )}
            {phase === "listening" && !prompt && <p className="text-sm text-neutral-400">Go on, I'm all ears.</p>}
            {prompt && <p className="text-sm text-neutral-400">{prompt}</p>}
            {phase === "thinking" && status !== LABELS.thinking && !reply && !permission && <p className="text-sm text-cyan-300">{status}</p>}
            {reply && (
              <p className="max-h-48 select-text overflow-y-auto whitespace-pre-wrap text-[15px] leading-relaxed">{reply}</p>
            )}
            {offline && reply && <p className="text-xs text-neutral-400">That was my offline brain, so maybe double-check it.</p>}
            {error && (
              <p role="alert" className="text-sm text-red-300">
                {error}
              </p>
            )}
          </div>
        </div>

        {permission && (
          <div role="alertdialog" aria-label="Permission" className="flex items-center gap-2 rounded-2xl bg-neutral-900 py-2 pl-4 pr-2">
            <p className="max-h-32 min-w-0 flex-1 overflow-y-auto break-words text-[15px]">{permission.question}</p>
            <Action quiet label="Don't allow" onClick={() => answer(permission.id, false)} />
            <Action label="Allow" onClick={() => answer(permission.id, true)} />
          </div>
        )}

        {due.length > 0 && (
          <ul aria-label="Reminders" className="flex max-h-44 flex-col gap-2 overflow-y-auto">
            {due.map(({ id, text, when }) => (
              <li key={id} className="flex items-center gap-2 rounded-2xl bg-neutral-900 py-2 pl-4 pr-2">
                <div className="min-w-0 flex-1">
                  <p className="break-words text-[15px]">{text}</p>
                  <p className="text-xs text-neutral-400">{when}</p>
                </div>
                <Action quiet label="In 10 min" onClick={() => handleReminder("snooze_reminder", id)} />
                <Action label="Done" onClick={() => handleReminder("finish_reminder", id)} />
              </li>
            ))}
          </ul>
        )}

        <form onSubmit={submit} className="flex items-center gap-2">
          <input
            ref={inputRef}
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            placeholder="Ask Gideon"
            aria-label="Ask Gideon"
            className="h-9 min-w-0 flex-1 rounded-full bg-neutral-800 px-4 text-sm outline-none placeholder:text-neutral-400 focus:ring-1 focus:ring-neutral-500"
          />
          {phase === "thinking" || phase === "speaking" ? (
            <Action label="Stop" onClick={stop} />
          ) : (
            <Action label={phase === "listening" ? "Stop listening" : "Talk"} onClick={toggleMic} />
          )}
        </form>
      </div>

      {/* One mascot for both sizes, so he moves between them. */}
      <Mascot mood={mood} gesture={gesture} look={look} className="notch-mascot pointer-events-none absolute left-0 top-0 h-24" />
    </main>
  );
}

/** Which way the cursor is from his eyes, or null once it has been still for a while. */
function useCursor(): [number, number] | null {
  const [direction, setDirection] = useState<[number, number] | null>(null);

  useEffect(() => {
    let timer: ReturnType<typeof setTimeout>;
    const unlisten = listen<[number, number]>("cursor", ({ payload: [x, y] }) => {
      const [dx, dy] = [x - EYES.x, y - EYES.y];
      const reach = Math.max(Math.hypot(dx, dy), 80);
      const next = [dx, dy].map((d) => Math.round((d / reach) * LOOK_STEPS) / LOOK_STEPS) as [number, number];
      setDirection((now) => (now && now[0] === next[0] && now[1] === next[1] ? now : next));
      clearTimeout(timer);
      timer = setTimeout(() => setDirection(null), LOOK_AWAY_AFTER_MS);
    });
    return () => {
      clearTimeout(timer);
      unlisten.then((stop) => stop());
    };
  }, []);

  return direction;
}

function moodFor({ error, permission, phase, prompt, due }: NotchState): Mood {
  if (error) return "worried";
  if (permission) return "asking";
  return phase === "idle" && !prompt && due.length ? "reminding" : phase;
}

const reminderCount = (n: number) => (n === 1 ? "1 reminder" : `${n} reminders`);

function Action({ label, onClick, quiet }: { label: string; onClick: () => void; quiet?: boolean }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={`h-9 cursor-pointer whitespace-nowrap rounded-full px-4 text-sm font-medium outline-none focus-visible:ring-2 focus-visible:ring-cyan-400 ${
        quiet ? "bg-neutral-800 hover:bg-neutral-700" : "bg-neutral-100 text-black hover:bg-white"
      }`}
    >
      {label}
    </button>
  );
}
