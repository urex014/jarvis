#[cfg(target_os = "linux")]
mod notch;
#[cfg(not(target_os = "linux"))]
#[path = "notch_desktop.rs"]
mod notch;

use std::fs;
use std::io::{BufRead, BufReader, Write};
use std::net::{Ipv4Addr, TcpListener, TcpStream};
use std::path::PathBuf;
use std::thread;
use std::time::Duration;
use tauri::{AppHandle, Emitter, Manager};

/// Where the notch and the agent find each other. `daemon/ipc.py` explains how, and `daemon/paths.py` uses this too.
fn run_dir() -> PathBuf {
    if let Some(dir) = std::env::var_os("GIDEON_RUN") {
        return dir.into();
    }
    let data = std::env::var_os("XDG_DATA_HOME").filter(|d| !d.is_empty()).map(PathBuf::from);
    data.unwrap_or_else(|| std::env::home_dir().unwrap_or_default().join(".local/share"))
        .join("gideon/run")
}

/// Passes every event from the agent on to the interface, in order per connection.
fn forward_events(app: AppHandle) -> std::io::Result<()> {
    let mut secret = [0u8; 32];
    getrandom::fill(&mut secret).map_err(|e| std::io::Error::other(e.to_string()))?;
    let token: String = secret.iter().map(|byte| format!("{byte:02x}")).collect();
    let listener = TcpListener::bind((Ipv4Addr::LOCALHOST, 0))?;
    publish(&serde_json::json!({ "port": listener.local_addr()?.port(), "token": token }).to_string())?;
    thread::spawn(move || {
        for stream in listener.incoming().flatten() {
            let (app, token) = (app.clone(), token.clone());
            // The agent holds its connection open, so each one gets a thread.
            thread::spawn(move || {
                let mut lines = BufReader::new(stream).lines().map_while(Result::ok);
                if lines.next().is_none_or(|line| line != token) {
                    return;
                }
                for line in lines {
                    match serde_json::from_str::<serde_json::Value>(&line) {
                        Ok(event) if event["event"] == "quit" => app.exit(0),
                        Ok(event) => drop(app.emit("gideon-event", event)),
                        Err(_) => {}
                    }
                }
            });
        }
    });
    Ok(())
}

/// Writes the address where only this user can read it.
fn publish(address: &str) -> std::io::Result<()> {
    let dir = run_dir();
    fs::create_dir_all(&dir)?;
    let (file, new) = (dir.join("app.json"), dir.join("app.new"));
    let _ = fs::remove_file(&new);
    let mut options = fs::OpenOptions::new();
    options.write(true).create_new(true);
    #[cfg(unix)]
    std::os::unix::fs::OpenOptionsExt::mode(&mut options, 0o600);
    options.open(&new)?.write_all(address.as_bytes())?;
    fs::rename(new, file)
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
    tell_agent(serde_json::json!({ "action": "listen" }))
}

#[tauri::command]
fn stop_listening() -> Result<(), String> {
    tell_agent(serde_json::json!({ "action": "stop_listening" }))
}

/// Stops listening, thinking and speaking.
#[tauri::command]
fn stop_everything() -> Result<(), String> {
    tell_agent(serde_json::json!({ "action": "stop" }))
}

fn tell_agent(message: serde_json::Value) -> Result<(), String> {
    let send = || -> std::io::Result<()> {
        let address: serde_json::Value = serde_json::from_str(&fs::read_to_string(run_dir().join("agent.json"))?)?;
        let port = address["port"].as_u64().and_then(|port| u16::try_from(port).ok());
        let (Some(port), Some(token)) = (port, address["token"].as_str()) else {
            return Err(std::io::ErrorKind::InvalidData.into());
        };
        let mut agent = TcpStream::connect_timeout(&(Ipv4Addr::LOCALHOST, port).into(), Duration::from_secs(1))?;
        agent.write_all(format!("{token}\n{message}\n").as_bytes())
    };
    send().map_err(|_| "My brain isn't running. Restart me with: gideon.py restart".to_string())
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

/// Ctrl+Alt+G, which is Control+Option+G on a Mac. Win+G and Cmd+G already do something else in most apps.
#[cfg(not(target_os = "linux"))]
fn add_shortcut(app: &AppHandle) {
    use tauri_plugin_global_shortcut::{Builder, ShortcutState};
    let plugin = Builder::new()
        .with_shortcut("ctrl+alt+g")
        .map(|builder| {
            builder.with_handler(|app, _, event| {
                if event.state() == ShortcutState::Pressed {
                    let _ = app.emit("gideon-event", serde_json::json!({ "event": "shortcut" }));
                }
            })
        })
        .map(|builder| builder.build());
    match plugin {
        Ok(plugin) => {
            if let Err(e) = app.plugin(plugin) {
                eprintln!("Couldn't set up the shortcut: {e}"); // another app may use it
            }
        }
        Err(e) => eprintln!("Couldn't set up the shortcut: {e}"),
    }
}

pub fn run() {
    tauri::Builder::default()
        .setup(|app| {
            forward_events(app.handle().clone())?;
            let window = app.get_webview_window("main").ok_or("No window")?;
            notch::setup(&window)?;
            #[cfg(not(target_os = "linux"))]
            add_shortcut(app.handle());
            #[cfg(target_os = "macos")]
            app.set_activation_policy(tauri::ActivationPolicy::Accessory); // no Dock icon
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
