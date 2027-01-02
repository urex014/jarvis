//! Window placement on Mac and Windows: a small bar at the top centre of the screen.
//!
//! The window keeps one size, like on Linux. It's transparent around the notch, and clicks there go to whatever is
//! behind it. These systems can't do that for part of a window, so this follows the cursor and switches the whole one.

use std::sync::atomic::{AtomicI32, Ordering::Relaxed};
use std::thread;
use std::time::Duration;
use tauri::{Emitter, LogicalSize, PhysicalPosition, WebviewWindow};

/// Size of the closed notch. Keep in step with `CLOSED` in `src/App.tsx`.
const CLOSED: (i32, i32) = (190, 32);
/// Size of the window: as wide as the open notch, and taller than it gets.
const WINDOW: (i32, i32) = (480, 720);
const CURSOR_INTERVAL: Duration = Duration::from_millis(30);

/// The part that takes clicks, from the top centre. It also shows whether the notch is open.
static WIDTH: AtomicI32 = AtomicI32::new(CLOSED.0);
static HEIGHT: AtomicI32 = AtomicI32::new(CLOSED.1);
static OPEN: AtomicI32 = AtomicI32::new(0);

pub fn setup(window: &WebviewWindow) -> tauri::Result<()> {
    window.set_size(LogicalSize::new(WINDOW.0, WINDOW.1))?;
    #[cfg(target_os = "macos")]
    mac::float_above_menu_bar(window)?;
    place(window)?;
    window.set_ignore_cursor_events(true)?;
    window.show()?;
    let window = window.clone();
    thread::spawn(move || follow_cursor(&window));
    Ok(())
}

/// Top centre of the main screen.
fn place(window: &WebviewWindow) -> tauri::Result<()> {
    if let Some(screen) = window.primary_monitor()? {
        let scale = screen.scale_factor();
        let (left, width) = (f64::from(screen.position().x), f64::from(screen.size().width));
        #[cfg(target_os = "macos")]
        let below_camera = mac::camera_height(window)?;
        #[cfg(not(target_os = "macos"))]
        let below_camera = 0.0;
        window.set_position(PhysicalPosition::new(
            left + (width - f64::from(WINDOW.0) * scale) / 2.0,
            f64::from(screen.position().y) + below_camera * scale,
        ))?;
    }
    Ok(())
}

/// Takes clicks only while the cursor is over the notch, and tells the interface where the cursor is.
fn follow_cursor(window: &WebviewWindow) {
    let (mut last, mut inside) = (None, false);
    loop {
        thread::sleep(CURSOR_INTERVAL);
        // Nothing to do if the window can't be found, such as while the screen is locked.
        let Ok(position) = cursor(window) else { continue };
        let over = position.0.abs() <= WIDTH.load(Relaxed) / 2 && (0..HEIGHT.load(Relaxed)).contains(&position.1);
        if over != inside && window.set_ignore_cursor_events(!over).is_ok() {
            inside = over;
            let _ = window.emit("hover", over);
        }
        if OPEN.load(Relaxed) == 0 && last != Some(position) {
            let _ = window.emit("cursor", position);
            last = Some(position);
        }
    }
}

/// Where the cursor is from the top centre of the window.
fn cursor(window: &WebviewWindow) -> tauri::Result<(i32, i32)> {
    let (cursor, corner, scale) = (window.cursor_position()?, window.outer_position()?, window.scale_factor()?);
    Ok((
        ((cursor.x - f64::from(corner.x)) / scale) as i32 - WINDOW.0 / 2,
        ((cursor.y - f64::from(corner.y)) / scale) as i32,
    ))
}

/// Sets how much of the window, from the top centre, takes clicks.
pub fn set_area(window: &WebviewWindow, width: i32, height: i32, open: bool) -> tauri::Result<()> {
    WIDTH.store(width, Relaxed);
    HEIGHT.store(height, Relaxed);
    let was_open = OPEN.swap(i32::from(open), Relaxed) == 1;
    if open && !was_open {
        // The screen may have changed since it was last open.
        place(window)?;
    }
    Ok(())
}

#[cfg(target_os = "macos")]
mod mac {
    use objc2::MainThreadMarker;
    use objc2_app_kit::{NSScreen, NSStatusWindowLevel, NSWindow, NSWindowCollectionBehavior};
    use tauri::WebviewWindow;

    /// Windows normally stay below the menu bar and on one desktop.
    pub fn float_above_menu_bar(window: &WebviewWindow) -> tauri::Result<()> {
        let pointer = window.ns_window()?.cast::<NSWindow>();
        // SAFETY: Tauri returns its live NSWindow, and this runs on the main thread during setup.
        let native = unsafe { &*pointer };
        native.setLevel(NSStatusWindowLevel + 1);
        native.setCollectionBehavior(
            NSWindowCollectionBehavior::CanJoinAllSpaces
                | NSWindowCollectionBehavior::Stationary
                | NSWindowCollectionBehavior::FullScreenAuxiliary,
        );
        Ok(())
    }

    /// How far down the camera's notch reaches, because nothing behind it can be seen.
    pub fn camera_height(_: &WebviewWindow) -> tauri::Result<f64> {
        Ok(MainThreadMarker::new()
            .and_then(|main| NSScreen::screens(main).firstObject())
            .map_or(0.0, |screen| screen.safeAreaInsets().top))
    }
}
