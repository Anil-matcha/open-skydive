//! egui's bundled fonts don't cover Chinese. Only load a system font when
//! the language menu is opened, and keep the default fonts first.

use eframe::egui;

pub(super) fn install(ctx: &egui::Context) -> bool {
    #[cfg(target_os = "windows")]
    let data = {
        let Some(windows) = std::env::var_os("WINDIR") else {
            return false;
        };
        let fonts = std::path::PathBuf::from(windows).join("Fonts");
        ["msyh.ttc", "msjh.ttc", "simsun.ttc"]
            .iter()
            .find_map(|file| std::fs::read(fonts.join(file)).ok())
    };
    #[cfg(target_os = "linux")]
    let data = [
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/google-noto-sans-cjk-fonts/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    ]
    .iter()
    .find_map(|file| std::fs::read(file).ok());
    #[cfg(not(any(target_os = "windows", target_os = "linux")))]
    let data: Option<Vec<u8>> = None;

    let Some(data) = data else {
        return false;
    };
    let mut fonts = egui::FontDefinitions::default();
    fonts
        .font_data
        .insert("chinese".into(), egui::FontData::from_owned(data).into());
    for family in [egui::FontFamily::Proportional, egui::FontFamily::Monospace] {
        fonts.families.entry(family).or_default().push("chinese".into());
    }
    ctx.set_fonts(fonts);
    true
}

pub(super) fn available(ctx: &egui::Context) -> bool {
    ctx.fonts(|fonts| fonts.has_glyphs(&egui::FontId::proportional(14.0), "简体中文繁體"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn bundled_fonts_do_not_offer_unreadable_options() {
        let ctx = egui::Context::default();
        let _ = ctx.run(Default::default(), |ctx| assert!(!available(ctx)));
    }

    #[test]
    fn installed_chinese_font_covers_the_menu_and_task_output() {
        let ctx = egui::Context::default();
        if !install(&ctx) {
            return;
        }
        let _ = ctx.run(Default::default(), |ctx| {
            assert!(available(ctx));
            ctx.fonts(|fonts| {
                assert!(fonts.has_glyphs(&egui::FontId::monospace(14.0), "确认屏幕共享確認螢幕分享"));
            });
        });
    }
}
