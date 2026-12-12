//! Deterministic PRNG and arrival/sampling distributions without external crates.

use std::f64::consts::PI;

#[derive(Debug, Clone)]
pub struct Rng {
    state: u64,
}

impl Rng {
    pub fn new(seed: u64) -> Self {
        let mixed = seed.wrapping_add(0x9E37_79B9_7F4A_7C15);
        Self {
            state: if mixed == 0 {
                0xA076_1D64_78BD_642F
            } else {
                mixed
            },
        }
    }

    pub fn next_u64(&mut self) -> u64 {
        self.state = self.state.wrapping_add(0x9E37_79B9_7F4A_7C15);
        let mut z = self.state;
        z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
        z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
        z ^ (z >> 31)
    }

    /// Uniform float in [0, 1).
    pub fn next_f64(&mut self) -> f64 {
        ((self.next_u64() >> 11) as f64) * (1.0 / ((1u64 << 53) as f64))
    }

    /// Uniform float strictly in (0, 1).
    pub fn next_open_f64(&mut self) -> f64 {
        let u = self.next_f64();
        if u <= 1e-15 {
            1e-15
        } else if u >= 1.0 - 1e-15 {
            1.0 - 1e-15
        } else {
            u
        }
    }

    /// Uniform integer in [min, max] inclusive.
    pub fn range_inclusive(&mut self, min: i64, max: i64) -> i64 {
        if max <= min {
            return min;
        }
        let span = (max - min) as u64 + 1;
        min + (self.next_u64() % span) as i64
    }

    /// Standard normal sample using Box-Muller.
    pub fn next_normal(&mut self) -> f64 {
        let u1 = self.next_open_f64();
        let u2 = self.next_f64();
        (-2.0 * u1.ln()).sqrt() * (2.0 * PI * u2).cos()
    }

    /// Gamma(shape, scale=1) via Marsaglia-Tsang.
    pub fn next_gamma(&mut self, shape: f64) -> f64 {
        if shape <= 0.0 || !shape.is_finite() {
            return 1.0;
        }
        if shape < 1.0 {
            let g = self.next_gamma(shape + 1.0);
            let u = self.next_open_f64();
            return g * u.powf(1.0 / shape);
        }
        let d = shape - 1.0 / 3.0;
        let c = 1.0 / (9.0 * d).sqrt();
        loop {
            let x = self.next_normal();
            let v = 1.0 + c * x;
            if v <= 0.0 {
                continue;
            }
            let v3 = v * v * v;
            let u = self.next_open_f64();
            if u < 1.0 - 0.0331 * x * x * x * x {
                return d * v3;
            }
            if u.ln() < 0.5 * x * x + d * (1.0 - v3 + v3.ln()) {
                return d * v3;
            }
        }
    }

    /// Inter-arrival interval in seconds for the given distribution and rate (events/s).
    pub fn next_interval_s(
        &mut self,
        distribution: &str,
        rate: f64,
        gamma_shape: Option<f64>,
    ) -> f64 {
        if rate <= 0.0 || !rate.is_finite() {
            return 0.0;
        }
        match distribution {
            "poisson" => -self.next_open_f64().ln() / rate,
            "gamma" => {
                let k = gamma_shape.unwrap_or(1.0).max(1e-6);
                let scale = 1.0 / (rate * k);
                self.next_gamma(k) * scale
            }
            _ => 1.0 / rate,
        }
    }

    /// Pick index according to non-negative weights (total weight > 0).
    pub fn pick_weighted(&mut self, weights: &[f64]) -> Option<usize> {
        let total: f64 = weights.iter().copied().filter(|w| *w > 0.0).sum();
        if total <= 0.0 || !total.is_finite() {
            return None;
        }
        let mut target = self.next_f64() * total;
        for (idx, &w) in weights.iter().enumerate() {
            if w <= 0.0 {
                continue;
            }
            if target < w {
                return Some(idx);
            }
            target -= w;
        }
        weights.iter().rposition(|&w| w > 0.0)
    }
}

#[cfg(test)]
mod tests {
    use super::Rng;

    #[test]
    fn deterministic_intervals() {
        let mut a = Rng::new(42);
        let mut b = Rng::new(42);
        for _ in 0..10 {
            assert_eq!(
                a.next_interval_s("poisson", 5.0, None),
                b.next_interval_s("poisson", 5.0, None)
            );
            assert_eq!(
                a.next_interval_s("gamma", 5.0, Some(2.0)),
                b.next_interval_s("gamma", 5.0, Some(2.0))
            );
        }
    }

    #[test]
    fn constant_interval_exact() {
        let mut r = Rng::new(1);
        assert!((r.next_interval_s("constant", 4.0, None) - 0.25).abs() < 1e-12);
    }

    #[test]
    fn weighted_skips_zero() {
        let mut r = Rng::new(7);
        for _ in 0..50 {
            assert_eq!(r.pick_weighted(&[0.0, 3.0, 0.0]), Some(1));
        }
    }
}
