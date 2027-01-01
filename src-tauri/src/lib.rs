mod notch;

use std::fs;
use std::io::{BufRead, BufReader, Write};
use std::os::unix::net::{UnixListener, UnixStream};
use std::path::PathBuf;
use std::process::Command;
use std::thread;
use tauri::{AppHandle, Emitter, Manager};

/// Daemons send events here, one JSON object per line.
const APP_SOCKET: &str = "/tmp/gideon.sock";
/// The agent takes prompts here.
const AGENT_SOCKET: &str = "/tmp/gideon_agent.sock";

/// `GIDEON_HOME`, or the checkout this binary was built from.
fn project_dir() -> PathBuf {
    std::env::var_os("GIDEON_HOME")
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from(concat!(env!("CARGO_MANIFEST_DIR"), "/..")))
}

fn run_script(name: &str, args: &[&str]) -> Result<(), String> {
    let mut child = Command::new("bash")
        .arg(project_dir().join("scripts").join(name))
        .args(args)
        .spawn()
        .map_err(|e| format!("Couldn't run {name}: {e}"))?;
    thread::spawn(move || child.wait());
    Ok(())
}

/// Passes every daemon event on to the interface, in order per connection.
fn forward_events(app: AppHandle) -> std::io::Result<()> {
    let _ = fs::remove_file(APP_SOCKET);
    let listener = UnixListener::bind(APP_SOCKET)?;
    thread::spawn(move || {
        for stream in listener.incoming().flatten() {
            let app = app.clone();
            // Transcription holds its connection open, so each one gets a thread.
            thread::spawn(move || {
                for line in BufReader::new(stream).lines().map_while(Result::ok) {
                    if let Ok(event) = serde_json::from_str::<serde_json::Value>(&line) {
                        let _ = app.emit("gideon-event", event);
                    }
                }
            });
        }
    });
    Ok(())
}

#[tauri::command]
fn set_notch_area(app: AppHandle, width: i32, height: i32, open: bool) -> Result<(), String> {
    let window = app.get_webview_window("main").ok_or("No window")?;
    app.run_on_main_thread(move || {
        if let Err(e) = notch::set_area(&window, width, height, open) {
            eprintln!("Couldn't set the notch's area: {e}");
        }
    })
    .map_err(|e| e.to_string())
}

#[tauri::command]
fn start_listening() -> Result<(), String> {
    run_script("voice_route.sh", &["start"])
}

#[tauri::command]
fn stop_listening() -> Result<(), String> {
    run_script("voice_route.sh", &["stop"])
}

/// Stops the microphone, the agent and speech.
#[tauri::command]
fn stop_everything() -> Result<(), String> {
    run_script("emergency_stop.sh", &[])
}

fn tell_agent(message: serde_json::Value) -> Result<(), String> {
    UnixStream::connect(AGENT_SOCKET)
        .and_then(|mut socket| writeln!(socket, "{message}"))
        .map_err(|_| "The agent isn't running. Start it with scripts/start_all.sh.".to_string())
}

#[tauri::command]
fn send_prompt(prompt: String) -> Result<(), String> {
    tell_agent(serde_json::json!({ "action": "prompt", "prompt": prompt }))
}

/// Asks the agent to send any reminders that are due.
#[tauri::command]
fn app_started() -> Result<(), String> {
    tell_agent(serde_json::json!({ "action": "app_started" }))
}

#[tauri::command]
fn finish_reminder(id: i64) -> Result<(), String> {
    tell_agent(serde_json::json!({ "action": "finish_reminder", "id": id }))
}

#[tauri::command]
fn snooze_reminder(id: i64) -> Result<(), String> {
    tell_agent(serde_json::json!({ "action": "snooze_reminder", "id": id }))
}

/// Whether the agent may do what it asked about.
#[tauri::command]
fn answer_permission(id: i64, allowed: bool) -> Result<(), String> {
    tell_agent(serde_json::json!({ "action": "answer_permission", "id": id, "allowed": allowed }))
}

pub fn run() {
    tauri::Builder::default()
        .setup(|app| {
            forward_events(app.handle().clone())?;
            let window = app.get_webview_window("main").ok_or("No window")?;
            notch::setup(&window)?;
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            set_notch_area,
            start_listening,
            stop_listening,
            stop_everything,
            send_prompt,
            app_started,
            finish_reminder,
            snooze_reminder,
            answer_permission
        ])
        .run(tauri::generate_context!())
        .expect("error while running Gideon");
}
