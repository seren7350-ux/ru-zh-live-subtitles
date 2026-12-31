//! Adapter between Cocoa key codes and the controller's logical keys.
// These numbers stay inside the app. No Windows framework is linked on macOS.
pub const VK_BACKTAB: u16 = 48;
pub const VK_F8: u16 = 100;
pub const VK_TAB: u16 = VK_BACKTAB;
pub const VK_ESCAPE: u16 = 53;
pub const VK_RETURN: u16 = 36;
pub const VK_SPACE: u16 = 49;
pub const VK_L: u16 = 37;
pub const VK_H: u16 = 4;
pub const VK_Q: u16 = 12;
pub const VK_OEM_COMMA: u16 = 43;
pub const VK_OEM_2: u16 = 44;
pub const VK_UP: u16 = 126;
pub const VK_DOWN: u16 = 125;
pub const VK_LEFT: u16 = 123;
pub const VK_RIGHT: u16 = 124;
pub const VK_HOME: u16 = 115;
pub const VK_END: u16 = 119;
pub const VK_PRIOR: u16 = 116;
pub const VK_NEXT: u16 = 121;
pub const WM_LBUTTONDOWN: u32 = 0;
pub const WM_MOUSEMOVE: u32 = 1;
pub const WM_LBUTTONUP: u32 = 2;

// Common resize directions, matching the edge test in gesture.rs.
pub const HTNOWHERE: u32 = 0;
pub const HTCAPTION: u32 = 2;
pub const HTLEFT: u32 = 10;
pub const HTRIGHT: u32 = 11;
pub const HTTOP: u32 = 12;
pub const HTTOPLEFT: u32 = 13;
pub const HTTOPRIGHT: u32 = 14;
pub const HTBOTTOM: u32 = 15;
pub const HTBOTTOMLEFT: u32 = 16;
pub const HTBOTTOMRIGHT: u32 = 17;
