//! Planned events to Linux input operations, and the background-mode rule.
//!
//! Background mode never touches the pointer or the keyboard: on Linux it
//! acts only through AT-SPI on the bound target's elements (`press #N`,
//! `type #N`, `focus #N`), so coordinate input is refused there. Drive mode
//! posts system input through XTest (X11) or the RemoteDesktop portal
//! (Wayland); both use the operations below.

use openskydive_client_core::backend::Input;
use openskydive_client_core::lines::Button;
use openskydive_client_core::plan::{Held, PlannedEvent};
use openskydive_client_core::privacy::TargetBinding;
use openskydive_client_core::protocol::Mode;

use crate::keysyms;

#[derive(Debug, Clone, PartialEq)]
pub enum Op {
    /// Absolute pointer position in global points (X11 root pixels).
    Motion {
        x: f64,
        y: f64,
    },
    Button {
        button: Button,
        press: bool,
    },
    /// X button 4 to 7, `count` clicks.
    Scroll {
        x_button: u8,
        count: u32,
    },
    Key {
        keysym: u32,
        press: bool,
    },
    Sleep {
        ms: u64,
    },
}

pub fn ops(events: &[PlannedEvent]) -> Result<Vec<Op>, String> {
    let mut out = Vec::new();
    for e in events {
        match e {
            PlannedEvent::MouseMove { x, y } => out.push(Op::Motion { x: *x, y: *y }),
            PlannedEvent::MouseDown { button } => out.push(Op::Button {
                button: *button,
                press: true,
            }),
            PlannedEvent::MouseUp { button } => out.push(Op::Button {
                button: *button,
                press: false,
            }),
            PlannedEvent::Scroll { dx, dy } => {
                for (b, n) in keysyms::scroll_buttons(*dx, *dy) {
                    out.push(Op::Scroll { x_button: b, count: n });
                }
            }
            PlannedEvent::KeyDown { key } => out.push(Op::Key {
                keysym: keysyms::keysym(key)?,
                press: true,
            }),
            PlannedEvent::KeyUp { key } => out.push(Op::Key {
                keysym: keysyms::keysym(key)?,
                press: false,
            }),
            PlannedEvent::Unicode { text } => {
                for c in text.chars() {
                    let keysym = keysyms::char_keysym(c).ok_or("bad_command: control character in text")?;
                    out.push(Op::Key { keysym, press: true });
                    out.push(Op::Key { keysym, press: false });
                }
            }
            PlannedEvent::Sleep { ms } => out.push(Op::Sleep { ms: *ms }),
        }
    }
    Ok(out)
}

/// Send events through `send`, keeping `held` up to date. Everything is
/// checked before anything goes out. A press counts as held before it is sent
/// and a release only after, so a failure part way never forgets a held key.
pub fn post_held(
    events: &[PlannedEvent],
    held: &mut Held,
    send: &mut dyn FnMut(Op) -> Result<(), String>,
) -> Result<(), String> {
    let planned = events
        .iter()
        .map(|e| Ok((e, ops(std::slice::from_ref(e))?)))
        .collect::<Result<Vec<_>, String>>()?;
    for (event, ops) in planned {
        let release = matches!(event, PlannedEvent::KeyUp { .. } | PlannedEvent::MouseUp { .. });
        if !release {
            held.apply(event);
        }
        for op in ops {
            send(op)?;
        }
        if release {
            held.apply(event);
        }
    }
    Ok(())
}

/// Let go of everything in `held`; returns the names. Every release is tried
/// even when one fails, and all are forgotten either way.
pub fn release_held(held: &mut Held, send: &mut dyn FnMut(Op) -> Result<(), String>) -> Result<Vec<String>, String> {
    let events = std::mem::take(held);
    let mut failed = None;
    for event in events.release_events() {
        let sent = ops(&[event]).and_then(|ops| ops.into_iter().try_for_each(&mut *send));
        failed = failed.or(sent.err());
    }
    match failed {
        Some(e) => Err(format!("releasing {}: {e}", events.names().join(", "))),
        None => Ok(events.names()),
    }
}

pub const BACKGROUND_REFUSAL: &str = "bad_command: background mode on Linux acts on elements only (press #N, type #N, focus #N); pointer and keys need drive mode";

/// Background and dry-run input: posts nothing. Drive mode gets a real backend.
pub struct ElementsOnly;

impl Input for ElementsOnly {
    fn name(&self) -> &'static str {
        "at-spi"
    }
    fn post(
        &mut self,
        _events: &[PlannedEvent],
        mode: Mode,
        _target: Option<TargetBinding>,
    ) -> Result<&'static str, String> {
        match mode {
            Mode::Background => Err(BACKGROUND_REFUSAL.into()),
            Mode::Drive => Err("bad_command: drive mode was not set up for this session".into()),
            Mode::DryRun | Mode::Guide => Err("bad_command: this mode posts nothing".into()),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn events_to_ops() {
        let ev = vec![
            PlannedEvent::MouseMove { x: 10.5, y: 20.5 },
            PlannedEvent::MouseDown { button: Button::Left },
            PlannedEvent::MouseUp { button: Button::Left },
            PlannedEvent::Scroll { dx: 0, dy: 2 },
            PlannedEvent::KeyDown { key: "ctrl".into() },
            PlannedEvent::KeyUp { key: "ctrl".into() },
            PlannedEvent::Unicode { text: "é\n".into() },
            PlannedEvent::Sleep { ms: 5 },
        ];
        let o = ops(&ev).unwrap();
        assert_eq!(o[0], Op::Motion { x: 10.5, y: 20.5 });
        assert_eq!(o[3], Op::Scroll { x_button: 5, count: 2 });
        assert_eq!(
            o[4],
            Op::Key {
                keysym: 0xffe3,
                press: true
            }
        );
        assert_eq!(
            &o[6..10],
            &[
                Op::Key {
                    keysym: 0xe9,
                    press: true
                },
                Op::Key {
                    keysym: 0xe9,
                    press: false
                },
                Op::Key {
                    keysym: 0xff0d,
                    press: true
                },
                Op::Key {
                    keysym: 0xff0d,
                    press: false
                },
            ]
        );
        assert!(ops(&[PlannedEvent::KeyDown { key: "hyper".into() }]).is_err());
        assert!(ops(&[PlannedEvent::Unicode { text: "\u{7}".into() }]).is_err());
    }

    #[test]
    fn held_keys_and_buttons_are_tracked_and_all_released() {
        let mut held = Held::default();
        let hold = [
            PlannedEvent::KeyDown { key: "shift".into() },
            PlannedEvent::MouseDown { button: Button::Left },
        ];
        post_held(&hold, &mut held, &mut |_| Ok(())).unwrap();
        assert_eq!(held.names(), ["shift", "mouse_left"]);
        let mut sent = Vec::new();
        let names = release_held(&mut held, &mut |op| {
            sent.push(op);
            Ok(())
        });
        assert_eq!(names.unwrap(), ["shift", "mouse_left"]);
        assert_eq!(
            sent,
            [
                Op::Button {
                    button: Button::Left,
                    press: false
                },
                Op::Key {
                    keysym: 0xffe1,
                    press: false
                },
            ]
        );
        assert!(held.is_empty());
    }

    #[test]
    fn a_failure_part_way_never_forgets_a_held_key() {
        let mut held = Held::default();
        let press = [PlannedEvent::KeyDown { key: "ctrl".into() }];
        assert!(post_held(&press, &mut held, &mut |_| Err("lost".into())).is_err());
        assert_eq!(held.names(), ["ctrl"], "the press may have gone out");
        let release = [PlannedEvent::KeyUp { key: "ctrl".into() }];
        assert!(post_held(&release, &mut held, &mut |_| Err("lost".into())).is_err());
        assert_eq!(held.names(), ["ctrl"], "the release may not have gone out");
        // A bad event refuses the whole line before anything is sent.
        let bad = [
            PlannedEvent::KeyDown { key: "shift".into() },
            PlannedEvent::KeyDown { key: "hyper".into() },
        ];
        assert!(post_held(&bad, &mut held, &mut |_| panic!("sent")).is_err());
        assert_eq!(held.names(), ["ctrl"]);
        // Every release is tried, even after one failed.
        held.apply(&PlannedEvent::MouseDown { button: Button::Left });
        let mut tried = 0;
        let r = release_held(&mut held, &mut |_| {
            tried += 1;
            Err("lost".into())
        });
        assert!(r.unwrap_err().contains("ctrl, mouse_left"));
        assert_eq!((tried, held.is_empty()), (2, true));
    }

    #[test]
    fn background_never_posts_coordinates() {
        let mut i = ElementsOnly;
        let r = i.post(&[PlannedEvent::MouseMove { x: 1.0, y: 1.0 }], Mode::Background, None);
        assert_eq!(r, Err(BACKGROUND_REFUSAL.into()));
        assert!(i.post(&[], Mode::Guide, None).is_err());
    }
}
