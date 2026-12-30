use std::fs;
use std::io::{BufRead, BufReader};
use std::os::unix::net::UnixListener;
use std::path::{Path, PathBuf};
use std::process::Command;
use tauri::{Emitter, Manager};

const SOCKET_PATH: &str = "/tmp/gideon.sock";

fn get_voice_script_path() -> PathBuf {
    if let Ok(cwd) = std::env::current_dir() {
        let local_script = cwd.join("scripts/voice_route.sh");
        if local_script.exists() {
            return local_script;
        }
    }
    PathBuf::from("/home/cryptic/projects/gideon/scripts/voice_route.sh")
}

fn trigger_voice_routing() {
    let script = get_voice_script_path();
    if script.exists() {
        let _ = Command::new("bash")
            .arg(script)
            .arg("start")
            .spawn();
    }
}

fn handle_incoming_ipc(app_handle: &tauri::AppHandle, line: &str) {
    let payload: serde_json::Value = match serde_json::from_str(line.trim()) {
        Ok(val) => val,
        Err(_) => return,
    };

    let event_type = payload.get("event").and_then(|e| e.as_str()).unwrap_or("");

    match event_type {
        "wake_word" => {
            let phrase = payload
                .get("phrase")
                .and_then(|p| p.as_str())
                .unwrap_or("gideon");

            if let Some(window) = app_handle.get_webview_window("main") {
                let _ = window.show();
                let _ = window.unminimize();
                let _ = window.set_focus();
                let _ = window.emit(
                    "wake-word-detected",
                    serde_json::json!({
                        "phrase": phrase,
                        "timestamp": std::time::SystemTime::now()
                            .duration_since(std::time::UNIX_EPOCH)
                            .unwrap_or_default()
                            .as_millis()
                    }),
                );
            }
            trigger_voice_routing();
        }
        "stt_partial" => {
            if let Some(window) = app_handle.get_webview_window("main") {
                let _ = window.emit("stt-partial", payload);
            }
        }
        "stt_final" => {
            if let Some(window) = app_handle.get_webview_window("main") {
                let _ = window.emit("stt-final", payload);
            }
        }
        "stt_state" => {
            if let Some(window) = app_handle.get_webview_window("main") {
                let _ = window.emit("stt-state", payload);
            }
        }
        "command_handoff" => {
            if let Some(window) = app_handle.get_webview_window("main") {
                let _ = window.emit("command-handoff", &payload);
                let _ = window.emit(
                    "agent-status",
                    serde_json::json!({
                        "status": "[Analyzing prompt & planning strategy...]",
                        "is_busy": true
                    }),
                );
            }
            if let Some(prompt) = payload.get("prompt").and_then(|p| p.as_str()) {
                let script = PathBuf::from("/home/cryptic/projects/gideon/.venv/bin/python");
                let bridge = PathBuf::from("/home/cryptic/projects/gideon/daemon/agy_bridge.py");
                if script.exists() && bridge.exists() {
                    let _ = Command::new(script)
                        .arg(bridge)
                        .arg("--prompt")
                        .arg(prompt)
                        .spawn();
                }
            }
        }
        "agent_status" => {
            if let Some(window) = app_handle.get_webview_window("main") {
                let _ = window.emit("agent-status", payload);
            }
        }
        "agent_response" => {
            if let Some(window) = app_handle.get_webview_window("main") {
                let _ = window.emit("agent-response", payload);
            }
        }
        "agent_delta" => {
            if let Some(window) = app_handle.get_webview_window("main") {
                let _ = window.emit("agent-delta", payload);
            }
        }
        "tts_state" => {
            if let Some(window) = app_handle.get_webview_window("main") {
                let _ = window.emit("tts-state", payload);
            }
        }
        _ => {}
    }
}

#[tauri::command]
fn hide_window(app_handle: tauri::AppHandle) -> Result<(), String> {
    if let Some(window) = app_handle.get_webview_window("main") {
        window.hide().map_err(|e| e.to_string())?;
    }
    Ok(())
}

#[tauri::command]
fn trigger_voice_route() -> Result<String, String> {
    trigger_voice_routing();
    Ok("Voice routing script dispatched".to_string())
}

#[tauri::command]
fn stop_voice_route() -> Result<String, String> {
    let script = get_voice_script_path();
    if script.exists() {
        let _ = Command::new("bash")
            .arg(script)
            .arg("stop")
            .spawn();
    }
    Ok("Voice capture terminated".to_string())
}

#[tauri::command]
fn submit_agy_prompt(app_handle: tauri::AppHandle, prompt: String) -> Result<String, String> {
    if let Some(window) = app_handle.get_webview_window("main") {
        let _ = window.emit(
            "agent-status",
            serde_json::json!({
                "status": "[Analyzing prompt & planning strategy...]",
                "prompt": &prompt,
                "is_busy": true
            }),
        );
    }

    let script = PathBuf::from("/home/cryptic/projects/gideon/.venv/bin/python");
    let bridge = PathBuf::from("/home/cryptic/projects/gideon/daemon/agy_bridge.py");
    if script.exists() && bridge.exists() {
        let _ = Command::new(script)
            .arg(bridge)
            .arg("--prompt")
            .arg(&prompt)
            .spawn();
    }
    Ok("Prompt forwarded to agy agent".to_string())
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .setup(|app| {
            let app_handle = app.handle().clone();

            // Spawn background thread to listen on Unix domain socket for wake-word daemon
            std::thread::spawn(move || {
                let socket_path = Path::new(SOCKET_PATH);
                if socket_path.exists() {
                    let _ = fs::remove_file(socket_path);
                }

                if let Ok(listener) = UnixListener::bind(socket_path) {
                    for stream in listener.incoming() {
                        if let Ok(stream) = stream {
                            let mut reader = BufReader::new(stream);
                            let mut line = String::new();
                            if reader.read_line(&mut line).is_ok() && !line.is_empty() {
                                handle_incoming_ipc(&app_handle, &line);
                            }
                        }
                    }
                }
            });

            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            hide_window,
            trigger_voice_route,
            stop_voice_route,
            submit_agy_prompt
        ])
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}
