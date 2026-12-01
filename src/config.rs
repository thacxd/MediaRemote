use serde_json::{Map, Value};
use std::{
    collections::BTreeSet,
    fs,
    io::{self, Write},
    net::Ipv4Addr,
    path::Path,
    sync::{Arc, RwLock},
};
use windows::Win32::NetworkManagement::IpHelper::{GetIpAddrTable, MIB_IPADDRROW_XP};

pub const PORT: u16 = 8765;
pub type Allowed = BTreeSet<Ipv4Addr>;
pub type Shared = Arc<RwLock<Access>>;

#[derive(Clone, Copy, PartialEq, Eq)]
pub struct Subnet {
    pub host: Ipv4Addr,
    mask: u32,
}

impl Subnet {
    pub fn contains(self, peer: Ipv4Addr) -> bool {
        u32::from(self.host) & self.mask == u32::from(peer) & self.mask
    }
}

pub struct Access {
    pub allowed: Allowed,
    pub subnets: Vec<Subnet>,
}

impl Access {
    pub fn admits(&self, host: Ipv4Addr, peer: Ipv4Addr) -> bool {
        self.allowed.contains(&peer)
            && self
                .subnets
                .iter()
                .any(|net| net.host == host && net.contains(peer))
    }

    pub fn urls(&self, include_loopback: bool) -> Vec<String> {
        let mut networks: Vec<_> = self
            .subnets
            .iter()
            .filter(|net| include_loopback || !net.host.is_loopback())
            .collect();
        networks.sort_by_key(|net| {
            (
                net.host.is_loopback(),
                !self.allowed.iter().any(|peer| net.contains(*peer)),
                net.host,
            )
        });
        networks.dedup_by_key(|net| net.host);
        networks
            .iter()
            .map(|net| format!("http://{}:{PORT}", net.host))
            .collect()
    }

    pub fn tooltip(&self) -> String {
        if self.allowed.is_empty() {
            return "Media Remote\nNo IPs allowed".into();
        }
        let matched = |net: &&Subnet| self.allowed.iter().any(|peer| net.contains(*peer));
        let mut hosts: Vec<_> = self
            .subnets
            .iter()
            .filter(matched)
            .filter(|net| !net.host.is_loopback())
            .map(|net| net.host)
            .collect();
        hosts.sort_unstable();
        hosts.dedup();
        if !hosts.is_empty() {
            return hosts
                .into_iter()
                .take(3)
                .fold("Media Remote".into(), |tip, host| {
                    format!("{tip}\nhttp://{host}:{PORT}")
                });
        }
        if let Some(net) = self
            .subnets
            .iter()
            .filter(matched)
            .find(|net| net.host.is_loopback())
        {
            return format!("Media Remote (PC only)\nhttp://{}:{PORT}", net.host);
        }
        if self.subnets.is_empty() {
            return "Media Remote\nLocal IP unavailable".into();
        }
        "Media Remote\nNo local IP matches the allowlist".into()
    }
}

fn read_config(path: &Path) -> io::Result<Map<String, Value>> {
    match fs::read(path) {
        Ok(bytes) => {
            let bytes = bytes.strip_prefix(&[0xef, 0xbb, 0xbf]).unwrap_or(&bytes);
            serde_json::from_slice(bytes).map_err(|error| {
                io::Error::other(format!("Could not read {}: {error}", path.display()))
            })
        }
        Err(error) if error.kind() == io::ErrorKind::NotFound => Ok(Map::from_iter([(
            "allowed_ips".into(),
            Value::Array(Vec::new()),
        )])),
        Err(error) => Err(error),
    }
}

pub fn load(path: &Path) -> io::Result<Allowed> {
    let config = read_config(path)?;
    let list = config
        .get("allowed_ips")
        .and_then(Value::as_array)
        .ok_or_else(|| io::Error::other("allowed_ips must be a list of IPv4 address strings."))?;
    list.iter()
        .map(|value| {
            value
                .as_str()
                .ok_or_else(|| io::Error::other("Expected an IPv4 address string."))
                .and_then(parse_ip)
        })
        .collect()
}

fn parse_ip(text: &str) -> io::Result<Ipv4Addr> {
    text.parse()
        .map_err(|_| io::Error::other(format!("Invalid IPv4 address: {text}")))
}

pub fn save(path: &Path, text: &str) -> io::Result<Allowed> {
    let allowed: Allowed = text
        .lines()
        .map(str::trim)
        .filter(|line| !line.is_empty())
        .map(parse_ip)
        .collect::<io::Result<_>>()?;
    let mut config = read_config(path)?;
    config.insert("allowed_ips".into(), serde_json::to_value(&allowed)?);
    let directory = path
        .parent()
        .ok_or_else(|| io::Error::other("Missing settings directory."))?;
    let mut file = tempfile::Builder::new()
        .prefix(".media-remote-")
        .tempfile_in(directory)?;
    serde_json::to_writer_pretty(&mut file, &config)?;
    file.write_all(b"\n")?;
    file.as_file().sync_all()?;
    file.persist(path).map_err(|error| error.error)?;
    Ok(allowed)
}

fn local_network(host: Ipv4Addr, mask: u32) -> Option<Subnet> {
    if host.is_loopback() {
        return Some(Subnet {
            host,
            mask: u32::MAX,
        });
    }
    if host.is_unspecified()
        || mask == u32::MAX
        || mask != u32::MAX << mask.trailing_zeros().min(31)
    {
        return None;
    }
    let network = u32::from(host) & mask;
    let end = network | !mask;
    // Match the upstream IPv4 private ranges, including carrier-grade NAT.
    const LOCAL_RANGES: [(u32, u8); 12] = [
        (0x00000000, 8),
        (0x0a000000, 8),
        (0x64400000, 10),
        (0xa9fe0000, 16),
        (0xac100000, 12),
        (0xc0000000, 24),
        (0xc0000200, 24),
        (0xc0a80000, 16),
        (0xc6120000, 15),
        (0xc6336400, 24),
        (0xcb007100, 24),
        (0xf0000000, 4),
    ];
    let reserved = |address| address == 0xc0000009 || address == 0xc000000a;
    LOCAL_RANGES
        .iter()
        .any(|&(first, prefix)| {
            let last = first | (u32::MAX >> prefix);
            first <= network && end <= last && !reserved(network) && !reserved(end)
        })
        .then_some(Subnet { host, mask })
}

pub fn local_subnets() -> io::Result<Vec<Subnet>> {
    let mut size = 1024u32;
    for _ in 0..3 {
        // The API writes a count followed by that many aligned MIB_IPADDRROW values.
        let mut buffer = vec![0u32; (size as usize).div_ceil(4)];
        match unsafe { GetIpAddrTable(Some(buffer.as_mut_ptr().cast()), &mut size, false) } {
            0 => {
                let count = buffer[0] as usize;
                let available = (buffer.len() * 4 - 4) / size_of::<MIB_IPADDRROW_XP>();
                if count > available {
                    return Err(io::Error::other("Invalid local network table."));
                }
                // The table is DWORD-aligned and the validated rows fit in the allocation.
                let rows = unsafe {
                    std::slice::from_raw_parts(
                        buffer.as_ptr().add(1).cast::<MIB_IPADDRROW_XP>(),
                        count,
                    )
                };
                return Ok(rows
                    .iter()
                    .filter_map(|row| {
                        local_network(
                            Ipv4Addr::from(row.dwAddr.to_ne_bytes()),
                            u32::from_be_bytes(row.dwMask.to_ne_bytes()),
                        )
                    })
                    .collect());
            }
            122 => continue,
            error => return Err(io::Error::from_raw_os_error(error as i32)),
        }
    }
    Err(io::Error::other("Local network table kept changing."))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn saved_config_keeps_unknown_fields_and_rejects_invalid_edits() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("config.json");
        assert!(load(&path).unwrap().is_empty());
        fs::write(&path, b"\xef\xbb\xbf{\"allowed_ips\":[],\"other\":42}").unwrap();
        let allowed = save(&path, " 192.168.1.3 \r\n127.0.0.1\n192.168.1.3").unwrap();
        assert_eq!(allowed.len(), 2);
        assert_eq!(allowed, load(&path).unwrap());
        assert_eq!(read_config(&path).unwrap()["other"], 42);
        assert!(save(&path, "bad").is_err());
        assert_eq!(allowed, load(&path).unwrap());
    }

    #[test]
    fn access_is_limited_to_allowed_peers_on_the_receiving_interface() {
        let host = "192.168.2.1".parse().unwrap();
        let peer = "192.168.2.2".parse().unwrap();
        let outside = "192.168.3.2".parse().unwrap();
        let loopback = Ipv4Addr::LOCALHOST;
        let access = Access {
            allowed: Allowed::from([peer, outside, loopback]),
            subnets: vec![
                local_network(host, 0xffff_ff00).unwrap(),
                local_network(loopback, 0xff00_0000).unwrap(),
            ],
        };
        assert!(access.admits(host, peer));
        assert!(access.admits(loopback, loopback));
        assert!(!access.admits(host, outside));
        assert!(!access.admits(loopback, peer));
        assert!(!access.admits(host, "192.168.2.3".parse().unwrap()));
        assert!(local_network("8.8.8.8".parse().unwrap(), 0xffff_ff00).is_none());
        assert!(local_network("100.64.0.1".parse().unwrap(), 0xffc0_0000).is_some());
    }
}
