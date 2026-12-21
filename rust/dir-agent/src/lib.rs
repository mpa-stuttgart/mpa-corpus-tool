//! `mpa-dir-agent` — a directory somewhere else, mirrored into the MPA corpus.
//!
//! What is NOT here is the point, as with every plugin: nothing of the engine
//! and nothing of the application. This program runs on somebody else's
//! machine — a workstation, a file server, a laptop in a lab — and knows the
//! platform only through the channel it dials.
//!
//! It is a library so that the tests beside it can reach the three things
//! worth guarding: what a configuration means, what a path may resolve to, and
//! what a revision is.

pub mod agent;
pub mod config;
pub mod rules;
pub mod scan;
pub mod watch;
