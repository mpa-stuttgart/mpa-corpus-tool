//! The program: read the configuration, then either report what it offers or
//! stay connected to the platform until somebody stops it.

use std::path::PathBuf;
use std::sync::Arc;

use anyhow::{Result, bail};
use clap::Parser;

use mpa_dir_agent::agent::{self, Agent};
use mpa_dir_agent::config::Config;
use mpa_dir_agent::rules::bytes;
use mpa_dir_agent::scan::{self, Tally};

#[derive(Parser, Debug)]
#[command(
    name = "mpa-dir-agent",
    about = "Mirror directories into the MPA corpus"
)]
struct Args {
    /// The configuration: which directories are mirrored, and on what terms.
    #[arg(long, value_name = "FILE", env = "MPA_AGENT_CONFIG")]
    config: Option<PathBuf>,
    /// One directory, as a shelf of projects, read-only and offered rather
    /// than created. What a configuration file says in six lines, for a look
    /// at a share before anybody writes one.
    #[arg(long, value_name = "DIR", conflicts_with = "config")]
    root: Option<PathBuf>,
    /// The platform, as a ws:// or wss:// address. Overrides the file.
    #[arg(long, env = "MPA_HOST")]
    host: Option<String>,
    /// A stable name for THIS agent. Overrides the file.
    #[arg(long, env = "MPA_INSTANCE")]
    instance: Option<String>,
    /// Print what would be offered and what is in it, then exit — for checking
    /// a configuration without leaving anything running.
    #[arg(long)]
    once: bool,
    /// Walk every source and print, per rule, how many files and bytes it
    /// decides, and how much is mirrored and how much is not — a dry run of
    /// the `files:` rules that connects nowhere.
    #[arg(long, conflicts_with = "once")]
    check: bool,
}

fn main() -> Result<()> {
    env_logger::Builder::from_env(env_logger::Env::default().default_filter_or("info"))
        .format_timestamp_secs()
        .init();
    let args = Args::parse();
    let mut config = match (&args.config, &args.root) {
        (Some(path), _) => Config::load(path)?,
        (None, Some(root)) => {
            if !root.is_dir() {
                bail!("not a directory: {}", root.display());
            }
            Config::from_root(root.clone())?
        }
        (None, None) => bail!("--config <file> or --root <dir>"),
    };
    if let Some(host) = args.host {
        config.host = host;
    }
    if let Some(instance) = args.instance {
        config.instance = Some(instance);
    }
    // The environment wins over the file: a secret belongs to the service that
    // runs this agent, not to a file that sits beside the share it mirrors.
    let secret = std::env::var("MPA_PLUGIN_SECRET")
        .ok()
        .filter(|s| !s.is_empty())
        .or_else(|| config.secret.clone());

    if args.once {
        return report(&config);
    }
    if args.check {
        print!("{}", check_report(&config));
        return Ok(());
    }
    let agent = Arc::new(Agent::new(config));
    let runtime = tokio::runtime::Builder::new_multi_thread()
        .enable_all()
        .build()?;
    runtime.block_on(async move {
        tokio::select! {
            _ = agent::run(agent, secret) => {}
            _ = tokio::signal::ctrl_c() => log::info!("stopping"),
        }
    });
    Ok(())
}

/// What this configuration offers, and how much is in each of them — the
/// question somebody has before they let it connect to anything.
fn report(config: &Config) -> Result<()> {
    let offers = scan::offers(config);
    println!("instance: {}", config.instance_id());
    println!("host:     {}", config.host);
    for offer in &offers {
        let files = scan::walk(config, &offer.path)
            .map(|e| e.len().to_string())
            .unwrap_or_else(|err| format!("unreadable ({err})"));
        let write: Vec<String> = offer.write.iter().map(|p| p.to_string()).collect();
        // Three states and not two, because that is the difference the platform
        // reads: "-" is this share having no opinion (its base is whatever the
        // platform decides), "none" is analysed for nothing at all.
        let aspects = match offer.aspects.as_deref() {
            None => "-".to_string(),
            Some([]) => "none".to_string(),
            Some(names) => names.join(","),
        };
        let analysis = match offer.analysis_enabled {
            Some(false) => "off",
            _ => "on",
        };
        println!(
            "  {:<28} {:<10} {:<7} write={:<22} for={:<24} analysis={:<3} group={:<16} files={}",
            offer.path,
            format!("{:?}", offer.mode).to_lowercase(),
            format!("{:?}", offer.create).to_lowercase(),
            if write.is_empty() {
                "-".to_string()
            } else {
                write.join(",")
            },
            aspects,
            analysis,
            offer.group.as_deref().unwrap_or("-"),
            files
        );
    }
    if offers.is_empty() {
        println!("  (nothing offered)");
    }
    Ok(())
}

fn tally(t: Tally) -> String {
    format!("{:>9} files {:>10}", t.files, bytes(t.bytes))
}

/// What `--check` prints: per source, per rule, and the totals.
fn check_report(config: &Config) -> String {
    let mut out = String::new();
    let mut mirrored = Tally::default();
    let mut not_mirrored = Tally::default();
    for (source, check) in config.sources.iter().zip(scan::check(config)) {
        out += &format!(
            "source {} ({}, {})\n",
            source.name,
            source.path.display(),
            format!("{:?}", source.mode).to_lowercase()
        );
        if let Some(error) = &check.error {
            out += &format!("  unreadable: {error}\n");
            continue;
        }
        for (index, (rule, counted)) in source.files.iter().zip(&check.rules).enumerate() {
            out += &format!(
                "  rule {:<3} {:<60} {}\n",
                index + 1,
                rule.to_string(),
                tally(*counted)
            );
        }
        out += &format!(
            "  {:<69} {}\n",
            "no rule (the project's scope)",
            tally(check.unruled)
        );
        if source.mode == mpa_dir_agent::config::Mode::Container {
            out += &format!(
                "  {:<69} {}\n",
                "loose in the container (no project)",
                tally(check.loose)
            );
        }
        out += &format!("  {:<69} {}\n", "mirrored", tally(check.mirrored));
        out += &format!("  {:<69} {}\n", "not mirrored", tally(check.not_mirrored));
        mirrored = mirrored.plus(check.mirrored);
        not_mirrored = not_mirrored.plus(check.not_mirrored);
    }
    out += &format!("total mirrored     {}\n", tally(mirrored));
    out += &format!("total not mirrored {}\n", tally(not_mirrored));
    out
}
