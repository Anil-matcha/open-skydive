//! Start an app by executable name without invoking a shell or passing arguments.

use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};

use openskydive_client_core::backend::AppLauncher;

pub struct WinAppLauncher;

impl AppLauncher for WinAppLauncher {
    fn open_app(&mut self, name: &str) -> Result<&'static str, String> {
        let name = name.trim();
        if name.is_empty()
            || name.len() > 128
            || name
                .chars()
                .any(|c| c.is_control() || matches!(c, '/' | '\\' | ':' | '"' | '\''))
        {
            return Err("bad_command: open expects an application name, without a path or arguments".into());
        }

        let executable = match Path::new(name).extension().and_then(|ext| ext.to_str()) {
            Some(ext) if ext.eq_ignore_ascii_case("exe") => name.to_string(),
            Some(_) => return Err("bad_command: Windows app names must be executable names".into()),
            None => format!("{name}.exe"),
        };
        let path = find_executable(&executable)
            .ok_or_else(|| format!("open_not_found: no app named {name:?} was found on this computer"))?;

        Command::new(path)
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .spawn()
            .map_err(|e| format!("open_not_found: could not start {name:?}: {e}"))?;
        Ok("process-launch")
    }
}

fn find_executable(name: &str) -> Option<PathBuf> {
    let current = std::env::current_dir().ok().and_then(|p| p.canonicalize().ok());
    let mut dirs = Vec::new();
    if let Some(root) = std::env::var_os("SystemRoot").or_else(|| std::env::var_os("WINDIR")) {
        let root = PathBuf::from(root);
        dirs.push(root.join("System32"));
        dirs.push(root);
    }
    if let Some(path) = std::env::var_os("PATH") {
        dirs.extend(std::env::split_paths(&path));
    }

    for dir in dirs {
        if !dir.is_absolute()
            || current
                .as_ref()
                .is_some_and(|cwd| dir.canonicalize().ok().as_ref() == Some(cwd))
        {
            continue;
        }
        let candidate = dir.join(name);
        if candidate.is_file() {
            return candidate.canonicalize().ok();
        }
    }
    None
}
