//! GigaAM v4 log mel frontend. The window and the 161x64 filter bank are
//! supplied with the checkpoint. Keep the final 160 samples across packets.
use anyhow::{Result, bail, ensure};
use rustfft::{Fft, FftPlanner, num_complex::Complex32};
use std::{fs::File, io::Read, path::Path, sync::Arc};
use zip::ZipArchive;

pub struct Features {
    fft: Arc<dyn Fft<f32>>,
    window: Vec<f32>,
    bank: Vec<f32>,
}
fn array(zip: &mut ZipArchive<File>, name: &str, n: usize) -> Result<Vec<f32>> {
    let mut data = vec![];
    zip.by_name(name)?
        .take((n * 4 + 4096) as u64)
        .read_to_end(&mut data)?;
    ensure!(
        data.starts_with(b"\x93NUMPY\x01\x00") && data.len() >= 10,
        "invalid NPY"
    );
    let skip = 10 + u16::from_le_bytes([data[8], data[9]]) as usize;
    ensure!(
        data.len() == skip + n * 4 && std::str::from_utf8(&data[10..skip])?.contains("<f4"),
        "invalid feature array"
    );
    Ok(data[skip..]
        .as_chunks::<4>()
        .0
        .iter()
        .map(|&b| f32::from_le_bytes(b))
        .collect())
}
impl Features {
    pub fn open(dir: &Path) -> Result<Self> {
        let mut zip = ZipArchive::new(File::open(dir.join("features.npz"))?)?;
        Ok(Self {
            fft: FftPlanner::new().plan_fft_forward(320),
            window: array(&mut zip, "window.npy", 320)?,
            bank: array(&mut zip, "filters.npy", 161 * 64)?,
        })
    }
    pub fn append(&self, wave: &mut Vec<f32>, pending: &mut Vec<[f32; 64]>, samples: &[f32]) {
        wave.extend_from_slice(samples);
        let mut frame = [Complex32::default(); 320];
        let mut scratch = vec![Complex32::default(); self.fft.get_inplace_scratch_len()];
        let mut used = 0;
        for block in wave.windows(320).step_by(160) {
            for ((z, x), w) in frame.iter_mut().zip(block).zip(&self.window) {
                *z = Complex32::new(x * w, 0.0);
            }
            self.fft.process_with_scratch(&mut frame, &mut scratch);
            let mut mel = [0f32; 64];
            for (bin, weights) in frame.iter().take(161).zip(self.bank.as_chunks::<64>().0) {
                let power = bin.norm_sqr();
                for (dst, w) in mel.iter_mut().zip(weights) {
                    *dst += power * w;
                }
            }
            for v in &mut mel {
                *v = v.clamp(1e-9, 1e9).ln();
            }
            pending.push(mel);
            used += 160;
        }
        wave.drain(..used);
    }
}

// Only the repeated SentencePiece entries are needed: RNNT already returns
// piece IDs. Reading their UTF-8 names preserves the word-boundary marker.
fn varint(data: &mut &[u8]) -> Result<usize> {
    let mut n = 0usize;
    for s in (0..usize::BITS).step_by(7) {
        let Some((&b, d)) = data.split_first() else {
            bail!("truncated tokenizer")
        };
        *data = d;
        n |= usize::from(b & 127) << s;
        if b < 128 {
            return Ok(n);
        }
    }
    bail!("invalid tokenizer")
}
fn bytes<'a>(data: &mut &'a [u8]) -> Result<&'a [u8]> {
    let n = varint(data)?;
    ensure!(n <= data.len(), "invalid tokenizer field length");
    let (s, r) = data.split_at(n);
    *data = r;
    Ok(s)
}
pub fn pieces(path: &Path) -> Result<Vec<String>> {
    let file = std::fs::read(path)?;
    let mut b = file.as_slice();
    let mut items = Vec::new();
    while !b.is_empty() && varint(&mut b)? == 10 {
        let mut entry = bytes(&mut b)?;
        ensure!(varint(&mut entry)? == 10, "unexpected SentencePiece entry");
        items.push(std::str::from_utf8(bytes(&mut entry)?)?.to_owned());
    }
    ensure!(items.len() == 1024, "unexpected vocabulary");
    Ok(items)
}
