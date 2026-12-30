#!/usr/bin/env python3
"""
Gideon agy Agent Bridge
Takes prompts from the app and transcription, runs them through the agy CLI,
and streams progress and replies back to the app.
"""

import os
import json
import signal
import asyncio
import logging
import subprocess
from pathlib import Path

from ipc import AGENT_SOCKET, APP_SOCKET, AppConnection

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] [GIDEON AGY-BRIDGE] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S"
)
logger = logging.getLogger("AgyBridge")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
running = True

def signal_handler(signum, frame):
    global running
    logger.info("Signal received. Terminating agy bridge...")
    running = False

signal.signal(signal.SIGINT, signal_handler)
signal.signal(signal.SIGTERM, signal_handler)

def map_tool_to_status(tool_name: str) -> str:
    """Translates agy tool calls into human-readable process status indicators."""
    tool = tool_name.lower()
    if any(k in tool for k in ["find", "list_dir", "dir", "glob"]):
        return "Searching files"
    elif any(k in tool for k in ["grep", "search"]):
        return "Searching"
    elif any(k in tool for k in ["view_file", "read", "cat"]):
        return "Reading files"
    elif any(k in tool for k in ["run_command", "bash", "exec"]):
        return "Running a command"
    elif any(k in tool for k in ["web", "fetch", "url", "curl"]):
        return "Looking online"
    elif any(k in tool for k in ["write", "replace", "edit"]):
        return "Editing files"
    else:
        return f"Using {tool_name}"

current_agy_process = None
current_tts_process = None

async def stop_all_execution(app: AppConnection):
    """Emergency stop: halts active agy process, audio players, and resets states."""
    global current_agy_process, current_tts_process
    logger.info(">>> EMERGENCY STOP ACTIVATED BY DIRECTIVE <<<")
    if current_agy_process:
        try:
            current_agy_process.kill()
        except Exception:
            pass
        current_agy_process = None

    if current_tts_process:
        try:
            current_tts_process.kill()
        except Exception:
            pass
        current_tts_process = None

    for p in ["paplay", "pw-play", "aplay"]:
        subprocess.run(["pkill", "-9", p], capture_output=True)

    if os.path.exists("/tmp/gideon_is_speaking"):
        try:
            os.remove("/tmp/gideon_is_speaking")
        except Exception:
            pass

    app.send_event("stop")

async def execute_agy_prompt(prompt: str, app: AppConnection):
    """Executes agy CLI with the prompt and streams process updates."""
    global current_agy_process

    # Kill any existing agent execution to prevent concurrent responses
    if current_agy_process:
        try:
            current_agy_process.kill()
        except Exception:
            pass
        current_agy_process = None

    logger.info("Executing agy prompt: '%s'", prompt)

    app.send_event("agent_status", {
        "status": "Thinking",
        "prompt": prompt,
        "is_busy": True
    })

    # Strict voice directive: short, crisp, under 25 words without tool delays
    brief_prompt = (
        f"{prompt}\n\n"
        f"[VOICE DIRECTIVE: Provide an immediate vocal answer in 1-2 concise sentences, strictly under 25 words total. "
        f"Do not call tools or execute terminal commands unless explicitly asked to perform an action. Address user as Sir.]"
    )

    cmd = [
        "agy",
        "--model=gemini-3.8-flash-low",
        "--effort=low",
        "--disable-slash-commands",
        "--output-format", "stream-json",
        "--dangerously-skip-permissions",
        f"--print={brief_prompt}"
    ]

    try:
        process = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=None,  # goes to this daemon's log
            cwd=str(PROJECT_ROOT)
        )
        current_agy_process = process

        response_chunks = []
        answered = False

        while True:
            line = await process.stdout.readline()
            if not line:
                break
            
            raw_line = line.decode("utf-8").strip()
            if not raw_line:
                continue

            try:
                data = json.loads(raw_line)
            except json.JSONDecodeError:
                continue

            ev = data.get("event")
            
            if ev == "step_update":
                step = data.get("step_update", {})
                step_type = step.get("step_type", "")

                if "tool" in step_type:
                    tool_name = step.get("tool_name") or step.get("tool", "tool")
                    status_text = map_tool_to_status(tool_name)
                    logger.info("Tool execution: %s", status_text)
                    app.send_event("agent_status", {
                        "status": status_text,
                        "is_busy": True
                    })
                elif step_type == "agent_response":
                    delta = step.get("text_delta", "")
                    if delta:
                        response_chunks.append(delta)
                        app.send_event("agent_status", {
                            "status": "Writing a reply",
                            "is_busy": True
                        })
                        app.send_event("agent_delta", {
                            "delta": delta,
                            "accumulated": "".join(response_chunks)
                        })
                elif "think" in step_type:
                    app.send_event("agent_status", {
                        "status": "Thinking",
                        "is_busy": True
                    })

            elif ev == "result":
                res = data.get("result", {})
                answered = True
                final_response = res.get("response", "").strip() or "".join(response_chunks).strip()
                logger.info("Agent response complete (%d characters)", len(final_response))
                app.send_event("agent_response", {
                    "response": final_response,
                    "status": "SUCCESS",
                    "done": True
                })
                if final_response:
                    asyncio.create_task(invoke_tts_synthesis(final_response))

        await process.wait()

        # A stopped or replaced run also ends without an answer, which isn't a failure.
        if not answered and current_agy_process is process:
            logger.error("agy exited with code %s and no reply", process.returncode)
            app.send_event("agent_status", {
                "status": "The agent stopped without a reply. See /tmp/gideon_agy_bridge.log.",
                "is_busy": False,
                "error": True
            })

    except Exception as e:
        logger.error("Error running agy CLI: %s", e)
        app.send_event("agent_status", {
            "status": f"Couldn't run the agent: {e}",
            "is_busy": False,
            "error": True
        })

async def invoke_tts_synthesis(text: str):
    """Spawns the TTS engine to synthesize and play the response audio."""
    global current_tts_process

    # Kill any existing TTS playback to prevent overlapping voices
    if current_tts_process:
        try:
            current_tts_process.kill()
        except Exception:
            pass
        current_tts_process = None

    for p in ["paplay", "pw-play", "aplay"]:
        subprocess.run(["pkill", "-9", p], capture_output=True)

    tts_script = str(PROJECT_ROOT / "daemon" / "tts_service.py")
    python_bin = str(PROJECT_ROOT / ".venv" / "bin" / "python")
    cmd = [python_bin, tts_script, text]
    try:
        proc = await asyncio.create_subprocess_exec(*cmd)
        current_tts_process = proc
        await proc.wait()
    except Exception as e:
        logger.error("Error executing TTS service: %s", e)
    finally:
        current_tts_process = None

async def start_unix_listener(agent_sock_path: str, app: AppConnection):
    """Listens on /tmp/gideon_agent.sock for prompts from Tauri or transcription daemon."""
    if os.path.exists(agent_sock_path):
        try:
            os.remove(agent_sock_path)
        except Exception:
            pass

    async def client_handler(reader, writer):
        try:
            data = await reader.readline()
            if data:
                line = data.decode("utf-8").strip()
                if line:
                    payload = json.loads(line)
                    action = payload.get("action")
                    event = payload.get("event")
                    if action in ("stop", "cancel") or event in ("stop", "cancel"):
                        asyncio.create_task(stop_all_execution(app))
                    else:
                        prompt = payload.get("prompt") or payload.get("text", "")
                        if prompt:
                            asyncio.create_task(execute_agy_prompt(prompt, app))
        except Exception as e:
            logger.debug("Agent socket handler error: %s", e)
        finally:
            writer.close()
            await writer.wait_closed()

    server = await asyncio.start_unix_server(client_handler, path=agent_sock_path)
    logger.info("Agent command handoff listener active at %s", agent_sock_path)
    return server

async def main_async():
    app = AppConnection(APP_SOCKET)
    server = await start_unix_listener(AGENT_SOCKET, app)
    logger.info("Gideon agent bridge ready.")
    try:
        while running:
            await asyncio.sleep(1)
    finally:
        server.close()
        if os.path.exists(AGENT_SOCKET):
            os.remove(AGENT_SOCKET)

def main():
    asyncio.run(main_async())

if __name__ == "__main__":
    main()
