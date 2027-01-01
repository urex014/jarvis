//! Window placement: a small bar fixed to the top centre of the screen.
//!
//! Wayland apps can't position their own windows, so on compositors with
//! layer-shell (Hyprland, Sway, KDE) the web view moves into a layer surface.
//! Elsewhere (X11, GNOME) it stays an always-on-top window.
//!
//! The window keeps one size, because resizing makes animations flicker. It's
//! transparent around the notch, and clicks there go to whatever is behind it.

use gtk::cairo::{RectangleInt, Region};
use gtk::gdk::CrossingMode;
use gtk::glib::{self, ControlFlow, Propagation};
use gtk::prelude::*;
use gtk_layer_shell::{Edge, KeyboardMode, Layer, LayerShell};
use std::cell::{Cell, RefCell};
use std::io::{Read, Write};
use std::os::unix::net::UnixStream;
use std::path::{Path, PathBuf};
use std::time::Duration;
use tauri::{Emitter, LogicalPosition, LogicalSize, WebviewWindow};

/// Size of the closed notch. Keep in step with `CLOSED` in `src/App.tsx`.
const CLOSED: (i32, i32) = (190, 32);
/// Size of the window: as wide as the open notch, and taller than it gets.
const WINDOW: (i32, i32) = (480, 720);
/// How often to look where the cursor is, while the notch is closed.
const CURSOR_INTERVAL: Duration = Duration::from_millis(50);

thread_local! {
    // GTK objects belong to the main thread.
    static SURFACE: RefCell<Option<gtk::ApplicationWindow>> = const { RefCell::new(None) };
    static OPEN: Cell<bool> = const { Cell::new(false) };
}

pub fn setup(window: &WebviewWindow) -> tauri::Result<()> {
    if gtk_layer_shell::is_supported() {
        let original = window.gtk_window()?;
        let surface = gtk::ApplicationWindow::builder().app_paintable(true).build();
        surface.set_application(original.application().as_ref());
        if let Some(visual) = WidgetExt::screen(&original).and_then(|s| s.rgba_visual()) {
            surface.set_visual(Some(&visual));
        }

        surface.init_layer_shell();
        surface.set_namespace("gideon");
        surface.set_layer(Layer::Overlay);
        surface.set_anchor(Edge::Top, true);
        // -1: sit on the screen edge even when a status bar reserves space.
        surface.set_exclusive_zone(-1);

        let content = window.default_vbox()?;
        original.remove(&content);
        surface.add(&content);
        surface.set_size_request(WINDOW.0, WINDOW.1);
        surface.show_all();
        SURFACE.with(|s| *s.borrow_mut() = Some(surface));
    } else {
        resize(window, WINDOW.0, WINDOW.1)?;
        window.show()?;
    }
    report_hover(window)?;
    follow_cursor(window.clone());
    set_area(window, CLOSED.0, CLOSED.1, false)
}

/// Tells the interface when the cursor enters or leaves the notch. The web page can't tell by itself, because it
/// also covers the see-through part of the window.
fn report_hover(window: &WebviewWindow) -> tauri::Result<()> {
    let (entered, left) = (window.clone(), window.clone());
    window.with_webview(move |view| {
        let view = view.inner();
        // Pressing a button also sends these, in another mode.
        view.connect_enter_notify_event(move |_, event| {
            if event.mode() == CrossingMode::Normal {
                let _ = entered.emit("hover", true);
            }
            Propagation::Proceed
        });
        view.connect_leave_notify_event(move |_, event| {
            if event.mode() == CrossingMode::Normal {
                let _ = left.emit("hover", false);
            }
            Propagation::Proceed
        });
    })
}

/// Tells the interface where the cursor is from the top centre of the screen, so the closed notch can watch it.
/// Wayland keeps this from apps, but Hyprland answers when asked. On other Wayland desktops nothing is sent.
fn follow_cursor(window: WebviewWindow) {
    let hyprland = hyprland_socket();
    if hyprland.is_none() && SURFACE.with(|s| s.borrow().is_some()) {
        return;
    }
    let mut last = None;
    glib::timeout_add_local(CURSOR_INTERVAL, move || {
        if !OPEN.get() {
            let position = cursor(&window, hyprland.as_deref());
            if position.is_some() && position != last {
                let _ = window.emit("cursor", position);
                last = position;
            }
        }
        ControlFlow::Continue
    });
}

fn cursor(window: &WebviewWindow, hyprland: Option<&Path>) -> Option<(i32, i32)> {
    let target = SURFACE.with(|s| s.borrow().clone()).or_else(|| window.gtk_window().ok())?;
    let display = target.display();
    let screen = display.monitor_at_window(&target.window()?)?.geometry();
    let (x, y) = match hyprland {
        Some(socket) => ask_hyprland(socket)?,
        None => {
            let (_, x, y) = display.default_seat()?.pointer()?.position();
            (x, y)
        }
    };
    Some((x - screen.x() - screen.width() / 2, y - screen.y()))
}

fn hyprland_socket() -> Option<PathBuf> {
    let session = std::env::var_os("HYPRLAND_INSTANCE_SIGNATURE")?;
    let runtime = std::env::var_os("XDG_RUNTIME_DIR")?;
    Some(Path::new(&runtime).join("hypr").join(session).join(".socket.sock"))
}

fn ask_hyprland(socket: &Path) -> Option<(i32, i32)> {
    let mut stream = UnixStream::connect(socket).ok()?;
    // This runs on the main thread, so never wait long.
    stream.set_read_timeout(Some(CURSOR_INTERVAL)).ok()?;
    stream.write_all(b"cursorpos").ok()?;
    let mut reply = String::new();
    stream.read_to_string(&mut reply).ok()?;
    let (x, y) = reply.trim().split_once(',')?;
    Some((x.trim().parse().ok()?, y.trim().parse().ok()?))
}

/// Sets how much of the window, from the top centre, takes clicks. Must run on the main thread.
pub fn set_area(window: &WebviewWindow, width: i32, height: i32, open: bool) -> tauri::Result<()> {
    OPEN.set(open);
    let area = Region::create_rectangle(&RectangleInt::new((WINDOW.0 - width) / 2, 0, width, height));
    if let Some(surface) = SURFACE.with(|s| s.borrow().clone()) {
        // Only take keyboard input while open, so typing elsewhere is never captured.
        surface.set_keyboard_mode(if open {
            KeyboardMode::OnDemand
        } else {
            KeyboardMode::None
        });
        surface.input_shape_combine_region(Some(&area));
        return Ok(());
    }
    let original = window.gtk_window()?;
    if WidgetExt::screen(&original).is_some_and(|s| s.is_composited()) {
        original.input_shape_combine_region(Some(&area));
        Ok(())
    } else {
        // Without transparency, the rest of the window would be black.
        resize(window, width, height)
    }
}

/// Keeps the window at the top centre of the screen.
fn resize(window: &WebviewWindow, width: i32, height: i32) -> tauri::Result<()> {
    window.set_size(LogicalSize::new(width, height))?;
    if let Some(monitor) = window.current_monitor()?.or(window.primary_monitor()?) {
        let scale = monitor.scale_factor();
        let origin = monitor.position().to_logical::<f64>(scale);
        let screen = monitor.size().to_logical::<f64>(scale);
        window.set_position(LogicalPosition::new(
            origin.x + (screen.width - f64::from(width)) / 2.0,
            origin.y,
        ))?;
    }
    Ok(())
}
