# Lantern — Development rules

Applies to every agent and contributor.

## Safety

- Push, merge to `main`, deploy, or restart a user's live Lantern process only when the owner says so. Say what you did and what you did not verify.
- Do not claim "done" without fresh test or browser evidence. Protect user drafts and live services.
- Raise conflicting or wrong requirements to the owner instead of forcing them.

## Engineering

1. Correctness first; then reliability, UX, performance, maintainability. Speed of delivery is last.
2. One responsibility per module, independently testable. No wrappers, duplicate state, compatibility shims or shadow implementations.
3. Characterise behaviour with tests before refactoring. Never edit a test to make degraded code pass; change a test only when the owner changes the requirement.
