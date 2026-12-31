/** Events the daemons send through the app socket. */
export type GideonEvent =
  | { event: "wake_word" }
  | { event: "stt_state"; state: "listening" | "idle" }
  | { event: "stt_partial" | "stt_final"; text: string }
  | { event: "command_handoff"; prompt: string }
  | { event: "agent_status"; status: string; is_busy: boolean; error?: boolean; prompt?: string }
  | { event: "agent_delta"; accumulated: string }
  | { event: "agent_response"; response: string; offline: boolean }
  | { event: "tts_state"; state: "speaking" | "finished" }
  | { event: "stop" };

/** Things the person does in the notch. */
export type UserAction =
  | { event: "open" }
  | { event: "close" }
  | { event: "listen" }
  | { event: "ask"; prompt: string }
  | { event: "failed"; message: string };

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
}

export const initialState: NotchState = {
  open: false,
  phase: "idle",
  prompt: "",
  status: "",
  reply: "",
  error: "",
  offline: false,
};

const listening: NotchState = { ...initialState, open: true, phase: "listening" };

export function reduce(state: NotchState, action: GideonEvent | UserAction): NotchState {
  switch (action.event) {
    case "open":
      return { ...state, open: true };
    case "close":
      return { ...state, open: false };
    case "wake_word":
    case "listen":
      return listening;
    case "stt_state":
      if (action.state === "listening") return state.phase === "listening" ? state : listening;
      return state.phase === "listening" ? { ...state, phase: "idle" } : state;
    case "stt_partial":
    case "stt_final":
      return state.phase === "listening" ? { ...state, prompt: action.text } : state;
    case "ask":
    case "command_handoff":
      return { ...initialState, open: true, phase: "thinking", prompt: action.prompt };
    case "agent_status":
      if (action.is_busy) {
        return { ...state, phase: "thinking", status: action.status, prompt: action.prompt ?? state.prompt };
      }
      return { ...state, phase: "idle", status: "", error: action.error ? action.status : "" };
    case "agent_delta":
      return { ...state, reply: action.accumulated };
    case "agent_response":
      return { ...state, phase: "idle", status: "", reply: action.response, offline: action.offline };
    case "tts_state":
      return { ...state, phase: action.state === "speaking" ? "speaking" : "idle" };
    case "stop":
      return { ...state, phase: "idle", status: "" };
    case "failed":
      return { ...state, open: true, phase: "idle", status: "", error: action.message };
    default:
      return state;
  }
}
