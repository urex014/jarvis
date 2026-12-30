//! Window placement: a small bar fixed to the top centre of the screen.
//!
//! Wayland apps can't position their own windows, so on compositors with
//! layer-shell (Hyprland, Sway, KDE) the web view moves into a layer surface.
//! Elsewhere (X11, GNOME) it stays an always-on-top window.

use gtk::prelude::*;
use gtk_layer_shell::{Edge, KeyboardMode, Layer, LayerShell};
use std::cell::RefCell;
use tauri::{LogicalPosition, LogicalSize, WebviewWindow};

/// Size of the closed notch. Keep in step with `CLOSED` in `src/App.tsx`.
const CLOSED: (i32, i32) = (190, 32);

thread_local! {
    // GTK objects belong to the main thread.
    static SURFACE: RefCell<Option<gtk::ApplicationWindow>> = const { RefCell::new(None) };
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
        surface.show_all();
        SURFACE.with(|s| *s.borrow_mut() = Some(surface));
    } else {
        window.show()?;
    }
    place(window, CLOSED.0, CLOSED.1, false)
}

/// Resizes the notch. Must run on the main thread.
pub fn place(window: &WebviewWindow, width: i32, height: i32, open: bool) -> tauri::Result<()> {
    let layered = SURFACE.with(|s| {
        s.borrow().as_ref().map(|surface| {
            // Only take keyboard input while open, so typing elsewhere is never captured.
            surface.set_keyboard_mode(if open {
                KeyboardMode::OnDemand
            } else {
                KeyboardMode::None
            });
            surface.set_size_request(width, height);
            surface.resize(width, height);
        })
    });
    if layered.is_none() {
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
    }
    Ok(())
}
