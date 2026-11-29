//! RUGSTAT P7 trader library.
//!
//! The trader only executes `order_request.v1` rows written by the Python Gatekeeper.
//! It never scores and never overrides the Scorer. It is hard-locked by [`lock::check`].
pub mod config;
pub mod executor;
pub mod keypair;
pub mod lock;
pub mod pumpportal;
pub mod rpc;
pub mod store;
pub mod time;
pub mod tx;
