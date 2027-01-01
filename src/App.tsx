import { FormEvent, useEffect, useReducer, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { GideonEvent, initialState, Phase, reduce } from "./events";
import Mascot from "./Mascot";
import "./App.css";

/** Keep in step with `CLOSED` in `src-tauri/src/notch.rs`. */
const CLOSED = { width: 190, height: 32 };
const OPEN_WIDTH = 480;
const ANIMATION_MS = 220;
const CLOSE_AFTER_MS = 4000;
const CLOSE_AFTER_ERROR_MS = 10000;

const LABELS: Record<Phase, string> = {
  idle: "Gideon",
  listening: "Listening",
  thinking: "Thinking",
  speaking: "Speaking",
};

export default function App() {
  const [state, dispatch] = useReducer(reduce, initialState);
  const [draft, setDraft] = useState("");
  const [hovered, setHovered] = useState(false);
  const [panelHeight, setPanelHeight] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);
  const clicked = useRef(false);
  const panelRef = useRef<HTMLDivElement>(null);
  const { open, phase, prompt, status, reply, error, offline, due, permission } = state;

  const mood = error ? "worried" : phase;

  const call = (command: string, args?: Record<string, unknown>) =>
    invoke(command, args).catch((e) => dispatch({ event: "failed", message: String(e) }));

  useEffect(() => {
    const unlisten = listen<GideonEvent>("gideon-event", (e) => dispatch(e.payload));
    // If the agent isn't running yet, it sends the reminders when it starts.
    unlisten.then(() => invoke("app_started")).catch(() => {});
    return () => {
      unlisten.then((stop) => stop());
    };
  }, []);

  // The window is only as big as the notch, so it never blocks clicks around it.
  useEffect(() => {
    if (!open) {
      const timer = setTimeout(() => invoke("resize_notch", { ...CLOSED, open }), ANIMATION_MS);
      return () => clearTimeout(timer);
    }
    const panel = panelRef.current!;
    const fit = () => {
      setPanelHeight(panel.offsetHeight);
      invoke("resize_notch", { width: OPEN_WIDTH, height: CLOSED.height + panel.offsetHeight, open });
    };
    const observer = new ResizeObserver(fit);
    observer.observe(panel);
    return () => observer.disconnect();
  }, [open]);

  // A click means they want to type. Waking by voice leaves the keyboard alone.
  useEffect(() => {
    if (open && clicked.current) inputRef.current?.focus();
    clicked.current = false;
  }, [open]);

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
      onMouseEnter={() => setHovered(true)}
      onMouseLeave={() => setHovered(false)}
      style={{
        width: open ? OPEN_WIDTH : CLOSED.width,
        height: open ? CLOSED.height + panelHeight : CLOSED.height,
        transitionDuration: `${ANIMATION_MS}ms`,
      }}
      className={`mx-auto overflow-hidden bg-black text-neutral-100 transition-[width,height,border-radius] ease-out ${
        open ? "rounded-b-3xl" : "rounded-b-2xl"
      }`}
    >
      <button
        type="button"
        onClick={toggle}
        aria-expanded={open}
        style={{ height: CLOSED.height }}
        className="flex w-full cursor-pointer items-center justify-center gap-2 text-xs font-medium outline-none focus-visible:underline"
      >
        {!open && <Mascot mood={mood} headOnly className="h-[27px] self-end" />}
        <span role="status">{phase === "idle" && due.length ? reminderCount(due.length) : permission ? "May I?" : LABELS[phase]}</span>
      </button>

      <div
        ref={panelRef}
        inert={!open}
        style={{ width: OPEN_WIDTH }}
        className={`flex flex-col gap-3 px-5 pb-5 pt-2 transition-opacity ${open ? "opacity-100" : "opacity-0"}`}
      >
        <div className="flex items-center gap-4">
          <Mascot mood={mood} className="h-24 shrink-0" />
          <div className="flex min-w-0 flex-1 flex-col gap-2">
            {phase !== "listening" && !prompt && !error && (
              <p className="text-[15px]">{due.length ? "You asked me to remind you, Sir." : "What can I do for you, Sir?"}</p>
            )}
            {phase === "listening" && !prompt && <p className="text-sm text-neutral-400">Go ahead, I'm listening.</p>}
            {prompt && <p className="text-sm text-neutral-400">{prompt}</p>}
            {phase === "thinking" && status !== LABELS.thinking && !reply && !permission && <p className="text-sm text-cyan-300">{status}</p>}
            {reply && (
              <p className="max-h-48 select-text overflow-y-auto whitespace-pre-wrap text-[15px] leading-relaxed">{reply}</p>
            )}
            {offline && reply && <p className="text-xs text-neutral-400">Answered offline, so it may be less accurate.</p>}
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
    </main>
  );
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
