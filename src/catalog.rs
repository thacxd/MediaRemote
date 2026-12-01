use crate::random_id;
use std::{
    collections::{HashMap, HashSet, VecDeque},
    time::{Duration, Instant},
};

#[derive(Clone)]
pub struct Source<T> {
    pub id: String,
    pub app: String,
    pub session: T,
}

struct Skip {
    app: String,
    peers: HashSet<String>,
    coexisting: HashSet<String>,
    deadline: Instant,
    confirmed: bool,
}

pub struct Catalog<T> {
    // Retain the session itself while its COM identity is in use.
    recent: VecDeque<(usize, Source<T>)>,
    skips: HashMap<String, Skip>,
}

impl<T: Clone> Catalog<T> {
    pub fn new() -> Self {
        Self {
            recent: VecDeque::new(),
            skips: HashMap::new(),
        }
    }

    pub fn track_skip(&mut self, source: &Source<T>, previous: &[Source<T>], now: Instant) {
        if source.app.is_empty() {
            return;
        }
        let peers = previous
            .iter()
            .filter(|peer| peer.id != source.id && peer.app == source.app)
            .map(|peer| peer.id.clone())
            .collect();
        self.skips.insert(
            source.id.clone(),
            Skip {
                app: source.app.clone(),
                peers,
                coexisting: HashSet::new(),
                deadline: now + Duration::from_secs(6),
                confirmed: false,
            },
        );
    }

    pub fn finish_skip(&mut self, id: &str, changed: bool) {
        if changed {
            if let Some(skip) = self.skips.get_mut(id) {
                skip.confirmed = true;
            }
        } else {
            self.skips.remove(id);
        }
    }

    pub fn is_changing(&self, id: &str, now: Instant) -> bool {
        self.skips.get(id).is_some_and(|skip| now < skip.deadline)
    }

    pub fn identify(
        &mut self,
        sessions: impl IntoIterator<Item = (usize, String, T)>,
        now: Instant,
    ) -> std::io::Result<Vec<Source<T>>> {
        let mut current = Vec::new();
        let mut keys = HashSet::new();
        for (key, app, session) in sessions {
            if !keys.insert(key) {
                continue;
            }
            let id = match self
                .recent
                .iter()
                .position(|(existing, _)| *existing == key)
            {
                Some(i) => self.recent.remove(i).expect("known index").1.id,
                None => random_id()?,
            };
            let source = Source { id, app, session };
            self.recent.push_back((key, source.clone()));
            current.push(source);
        }

        self.skips.retain(|_, skip| now < skip.deadline);
        // Two pending skips can see the same replacement. Leave both unbound in that case.
        let mut candidates: HashMap<String, Vec<String>> = HashMap::new();
        for (id, skip) in &mut self.skips {
            let siblings = current
                .iter()
                .filter(|source| source.app == skip.app && source.id != *id);
            if current.iter().any(|source| source.id == *id) {
                skip.coexisting
                    .extend(siblings.map(|source| source.id.clone()));
            } else if skip.confirmed
                && skip
                    .peers
                    .iter()
                    .all(|peer| current.iter().any(|source| source.id == *peer))
            {
                let mut replacements = siblings.filter(|source| {
                    !skip.peers.contains(&source.id) && !skip.coexisting.contains(&source.id)
                });
                if let Some(replacement) = replacements.next()
                    && replacements.next().is_none()
                {
                    candidates
                        .entry(replacement.id.clone())
                        .or_default()
                        .push(id.clone());
                }
            }
        }
        for (replacement, ids) in candidates {
            let [id] = ids.as_slice() else { continue };
            self.recent.retain(|(_, source)| source.id != *id);
            if let Some((_, entry)) = self
                .recent
                .iter_mut()
                .find(|(_, source)| source.id == replacement)
            {
                entry.id.clone_from(id);
            }
            if let Some(entry) = current.iter_mut().find(|source| source.id == replacement) {
                entry.id.clone_from(id);
            }
            self.skips.remove(id);
        }
        while self.recent.len() > current.len().max(128) {
            self.recent.pop_front();
        }
        Ok(current)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn identify(catalog: &mut Catalog<usize>, keys: &[usize], now: Instant) -> Vec<Source<usize>> {
        catalog
            .identify(keys.iter().map(|&key| (key, "Browser".into(), key)), now)
            .unwrap()
    }

    #[test]
    fn same_app_sessions_keep_separate_ids_and_skip_follows_one_replacement() {
        let mut catalog = Catalog::new();
        let now = Instant::now();
        let original = identify(&mut catalog, &[1, 2], now);
        assert_ne!(original[0].id, original[1].id);
        catalog.track_skip(&original[0], &original, now);
        catalog.finish_skip(&original[0].id, true);
        let updated = identify(&mut catalog, &[2, 3], now);
        assert_eq!(updated[0].id, original[1].id);
        assert_eq!(updated[1].id, original[0].id);
    }

    #[test]
    fn does_not_follow_a_coexisting_tab_or_multiple_candidates() {
        let mut catalog = Catalog::new();
        let now = Instant::now();
        let original = identify(&mut catalog, &[1], now);
        catalog.track_skip(&original[0], &original, now);
        let observed = identify(&mut catalog, &[1, 2], now);
        catalog.finish_skip(&original[0].id, true);
        let updated = identify(&mut catalog, &[2, 3, 4], now);
        assert_eq!(observed[1].id, updated[0].id);
        assert!(updated.iter().all(|source| source.id != original[0].id));
        assert!(catalog.is_changing(&original[0].id, now));
        assert!(!catalog.is_changing(&original[0].id, now + Duration::from_secs(6)));
        assert_eq!(identify(&mut catalog, &[2], now)[0].id, observed[1].id);
    }
}
