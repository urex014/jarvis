/** Events the daemons send through the app socket. */
export type GideonEvent =
  | { event: "wake_word" }
  /** The keyboard shortcut. `App` decides what it does. */
  | { event: "shortcut" }
  | { event: "stt_state"; state: "listening" | "idle" }
  | { event: "stt_partial" | "stt_final"; text: string }
  | { event: "command_handoff"; prompt: string }
  | { event: "agent_status"; status: string; is_busy: boolean; error?: boolean; prompt?: string }
  | { event: "agent_delta"; accumulated: string }
  | { event: "agent_response"; response: string; offline: boolean; done: boolean }
  | { event: "tts_state"; state: "speaking" | "finished" }
  | { event: "reminders"; due: Reminder[] }
  /** Something the agent may only do if the person agrees. An empty question means it's settled. */
  | ({ event: "permission" } & Permission)
  | { event: "stop" }
  | { event: "failed"; message: string };

export interface Permission {
  id: number;
  question: string;
}

export interface Reminder {
  id: number;
  text: string;
  when: string;
}

/** Things the person does in the notch. */
export type UserAction =
  | { event: "open" }
  | { event: "close" }
  | { event: "listen" }
  | { event: "ask"; prompt: string }
  | { event: "reminder_handled"; id: number };

export type Phase = "idle" | "listening" | "thinking" | "speaking";

export interface NotchState {
  open: boolean;
  phase: Phase;
  /** What the person said or typed. */
  prompt: string;
  /** What the agent is doing right now. */
  status: string;
  reply: string;
  error: string;
  /** The local model answered because the online one couldn't be reached. */
  offline: boolean;
  /** Something was done for the reply, such as setting a reminder. */
  done: boolean;
  /** Reminders that are due and haven't been dealt with. */
  due: Reminder[];
  /** What the agent is waiting for an answer to. */
  permission: Permission | null;
}

export const initialState: NotchState = {
  open: false,
  phase: "idle",
  prompt: "",
  status: "",
  reply: "",
  error: "",
  offline: false,
  done: false,
  due: [],
  permission: null,
};

/** Clears the last conversation, but not what's waiting for the person. */
const fresh = (state: NotchState): NotchState => ({ ...initialState, open: true, due: state.due, permission: state.permission });

export function reduce(state: NotchState, action: GideonEvent | UserAction): NotchState {
  switch (action.event) {
    case "open":
      return { ...state, open: true };
    case "close":
      return { ...state, open: false };
    case "wake_word":
    case "listen":
      return { ...fresh(state), phase: "listening" };
    case "stt_state":
      if (action.state === "listening") return state.phase === "listening" ? state : { ...fresh(state), phase: "listening" };
      return state.phase === "listening" ? { ...state, phase: "idle" } : state;
    case "stt_partial":
    case "stt_final":
      return state.phase === "listening" ? { ...state, prompt: action.text } : state;
    case "ask":
    case "command_handoff":
      return { ...fresh(state), phase: "thinking", prompt: action.prompt };
    case "agent_status":
      if (action.is_busy) {
        return { ...state, phase: "thinking", status: action.status, reply: "", prompt: action.prompt ?? state.prompt };
      }
      return { ...state, phase: "idle", status: "", error: action.error ? action.status : "" };
    case "agent_delta":
      return { ...state, reply: action.accumulated };
    case "agent_response":
      return { ...state, phase: "idle", status: "", reply: action.response, offline: action.offline, done: action.done };
    case "permission":
      if (!action.question) return { ...state, permission: null };
      return { ...state, open: true, phase: "thinking", permission: { id: action.id, question: action.question } };
    case "tts_state":
      if (state.permission) return state; // it's only reading the question aloud
      return { ...state, phase: action.state === "speaking" ? "speaking" : "idle" };
    case "reminders": {
      const isNew = action.due.some(({ id }) => !state.due.some((known) => known.id === id));
      // A new one replaces an old conversation, but never interrupts a current one.
      return { ...(isNew && state.phase === "idle" ? fresh(state) : state), due: action.due, open: state.open || isNew };
    }
    case "reminder_handled":
      return { ...state, due: state.due.filter(({ id }) => id !== action.id) };
    case "stop":
      return { ...state, phase: "idle", status: "", permission: null };
    case "failed":
      return { ...state, open: true, phase: "idle", status: "", error: action.message };
    default:
      return state;
  }
}
