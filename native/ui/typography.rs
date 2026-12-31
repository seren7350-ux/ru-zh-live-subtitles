#[derive(Debug, Copy, Clone, PartialEq, Eq, Hash)]
pub(super) enum Face {
    Ui,
    Chinese,
}
#[derive(Debug, Copy, Clone, PartialEq, Eq, Hash)]
pub struct Font {
    pub(super) face: Face,
    pub px: i32,
    pub(super) weight: i32,
}
impl Font {
    pub fn with_weight(self, weight: i32) -> Self {
        Self { weight, ..self }
    }
    pub fn ui(px: i32, emphasis: bool) -> Self {
        Self {
            face: Face::Ui,
            px,
            weight: if emphasis { 600 } else { 400 },
        }
    }
    pub fn cn(px: i32, emphasis: bool) -> Self {
        Self {
            face: Face::Chinese,
            px,
            weight: if emphasis { 600 } else { 400 },
        }
    }
    pub fn russian(px: i32) -> Self {
        Self {
            face: Face::Ui,
            px,
            weight: 500,
        }
    }
    pub fn chinese(px: i32) -> Self {
        Self {
            face: Face::Chinese,
            px,
            weight: 600,
        }
    }
    pub fn edge(self) -> f32 {
        (self.px as f32 * 0.044).clamp(1., 4.8)
    }
}
