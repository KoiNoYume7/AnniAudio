<!--
AnniAudio - system-wide audio mixer for Windows 11
Copyright (C) 2026 KoiNoYume7
SPDX-License-Identifier: GPL-3.0-or-later
-->

# AnniAudio — Adaptive Audio Vision

**Status:** Concept / Work in Progress  
**Scope:** Future development  
**Implementation:** Not planned for the current 0.13 polish campaign

## 1. Vision

Expand AnniAudio from a system-wide audio mixer into a context-aware audio management system that adapts to the user's activities, environment and preferences.

The goal is not simply to automate output selection, but to allow AnniAudio to make meaningful, context-dependent audio adjustments while preserving complete user control.

The fundamental philosophy is:

> Complexity under the hood. Simplicity on the surface. Control whenever the user wants it.

The system must be based entirely on deterministic logic. No AI, LLM, cloud inference or machine learning dependency is intended. Intelligence should emerge from combining available information, conditions and user-defined preferences.

## 2. Motivation and Existing Capabilities

The idea originated from recognizing how much contextual information AnniAudio already possesses.

AnniAudio can distinguish between inactive, active and playing applications, groups and outputs. It also maintains information about routing, volume, mute states and device availability.

Conceptually:

| State | Application | Output |
|---|---|---|
| Inactive | Application/session unavailable | Device unavailable |
| Active | Available but not producing audio | Available but idle |
| Playing | Producing audio | Receiving audio |

Additional properties, such as mute and volume, should be considered independently rather than necessarily being additional mutually exclusive states.

Combining these signals allows AnniAudio to recognize meaningful situations rather than reacting exclusively to individual device events.

For example, detecting that Bluetooth headphones connected is useful. Detecting that Bluetooth headphones connected while a game, communication application and media application are active provides considerably more context.

AnniAudio already possesses many of the necessary observations. The proposed feature introduces a decision-making layer that uses them.

The exact semantics and reliability of these existing signals must be verified before implementation.

## 3. Example Use Cases

### Desktop Gaming

The user has wired headphones, Bluetooth headphones and speakers.

Normally, all audio is routed to the wired headphones. When Bluetooth headphones connect, the user may want communication audio, or alternatively all audio, to follow them temporarily.

When the Bluetooth headphones disconnect, the appropriate normal routing should be restored.

Wired headphones may remain connected permanently, making simple newest-device selection insufficient.

### Shared Entertainment and Personal Work

The user is watching a movie with another person on a laptop connected to a TV or Bluetooth speaker.

The user connects Bluetooth headphones to work independently while the other person continues watching the movie.

Desired behavior:

- Media remains on the Bluetooth speaker or TV.
- Music, communication and other selected personal audio move to the headphones.
- Existing media playback remains uninterrupted.

However, connecting headphones does not necessarily mean that the user intends to split audio. The connection could be accidental or intended for a different purpose.

AnniAudio should therefore evaluate additional context, follow an approved routine or suggest an appropriate adjustment rather than blindly assuming intent.

### Gaming Detection

AnniAudio recognizes that a game is active and potentially producing audio.

Depending on the user's configuration, it could suggest or automatically activate a gaming scene containing preferred routing, volumes and DSP settings.

Application presence alone may not always be sufficient to determine the user's current activity.

## 4. Core Concepts

The proposed system distinguishes between four complementary concepts.

### Context — What is happening?

The observable state of the system.

Potential context sources include:

- Device availability and audio activity.
- Application availability and audio activity.
- Group activity and membership.
- Current routing, mute and volume states.
- Active scenes.
- Explicit user actions.
- Foreground application.
- Time of day.
- External display availability.
- Windows session and power state.

Some of these signals already exist within AnniAudio; others would require additional integrations.

### Preferences — What do I normally want?

Simple declarations of desired behavior.

For example, a user could define an ordered list of preferred outputs for an audio group.

AnniAudio would select an appropriate available output according to those preferences and the configured switching behavior.

Preferences should be optional and must not become a mandatory configuration layer for users with highly conditional requirements.

### Scenes — What do I want in this situation?

Reusable audio configurations representing particular activities or environments.

Examples include gaming, working, shared entertainment and night mode.

Scenes could define routing, volumes, mute states and DSP settings.

Partial scenes should be considered so that changing one aspect of the audio configuration does not unnecessarily overwrite unrelated settings.

### Routines — When should something happen?

Deterministic conditions and actions that respond to changes in context.

A routine could activate a scene, modify individual audio groups or apply temporary overrides.

Conceptually:

- When certain conditions become true,
- Apply or suggest a defined action,
- Maintain that behavior while appropriate,
- Reevaluate the configuration when those conditions change.

Multiple conditions, exceptions, priorities and actions should eventually be possible.

## 5. Balancing Complexity and Control

One of the central challenges is balancing configuration effort, automation and user control.

Requiring users to manually configure every possible situation defeats the purpose of automation. Conversely, excessive automatic behavior risks making AnniAudio unpredictable and frustrating.

The goal is to provide complete control without requiring users to exercise complete control.

Three conceptual configuration approaches are proposed:

| Approach | Purpose | Capabilities |
|---|---|---|
| Simple | Express normal preferences | Preferred outputs, fallbacks, routine templates |
| Adaptive | Configure different situations | Scenes, contextual suggestions, configurable routines |
| Advanced | Define precise behavior | Compound conditions, exceptions, priorities and overrides |

These should not represent three separate automation systems.

Instead, they should be different ways of interacting with the same underlying logic engine.

Users should ideally be able to combine approaches. Someone could use simple preferences for microphone selection, scenes for entertainment and advanced routines for communication audio.

A power user should not be forced to establish global preferences and then create numerous exceptions to compensate for them.

Complexity should be determined by the behavior being configured, not necessarily by a global user classification.

Whether these approaches should appear as explicit UI modes, progressive disclosure or another interaction model remains undecided.

## 6. Configuration Through Everyday Usage

AnniAudio should minimize the need for dedicated configuration sessions.

One proposed approach is allowing users to create preferences and routines through ordinary mixer interactions.

For example, a user manually moves music to Bluetooth headphones while media continues playing on a TV.

AnniAudio could offer:

- Just this time.
- Remember this behavior whenever these conditions apply.
- Always prefer these headphones for music.

The selected option would create an appropriate preference or deterministic routine.

Repeated manual actions could also be recognized through simple local event counting and predefined pattern matching.

AnniAudio could then suggest creating a permanent routine.

No AI or machine learning is necessary for this functionality.

Suggestions must be dismissible, rate-limited and configurable. Permanent rules must never be silently created.

## 7. Routine Templates

AnniAudio could provide a library of predefined, configurable routines.

Potential examples:

- Follow my headphones.
- Restore audio when a device disconnects.
- Activate gaming mode.
- Split shared entertainment and personal audio.
- Reduce speaker volume during configured hours.
- Adjust music volume during communication activity.

Templates reduce configuration effort without requiring users to understand the underlying rule system.

An important distinction is that preconfigured functionality does not necessarily mean preactivated functionality.

Potentially intrusive routines should require user approval before becoming active.

## 8. Intelligence vs. Autonomy

Context awareness and autonomy should be treated as separate concepts.

AnniAudio may understand a situation sufficiently to suggest a useful adjustment without necessarily having permission to execute it automatically.

Possible automation behaviors include:

- Manual operation.
- Suggest an adjustment.
- Automatically execute an approved adjustment.
- Disable or temporarily pause an adjustment.

These permissions should ideally be configurable per behavior or routine rather than exclusively through a global automation setting.

Where intent is ambiguous, preserving existing behavior or offering a suggestion is preferable to making an unwanted decision.

The system's intelligence should not determine how much control the user must surrender.

## 9. Conflict Resolution and Temporary Behavior

Multiple preferences, scenes and routines may apply simultaneously.

A proposed conceptual priority model is:

1. Explicit manual overrides.
2. Temporary routines and contextual overrides.
3. Active scenes.
4. Group preferences.
5. Global defaults.

This is a starting point for discussion, not a finalized priority model.

Conflicts should ideally be resolved per affected property and audio group rather than replacing the entire mixer configuration.

When a temporary condition ends, the effective configuration should be reevaluated using the remaining active conditions.

Blindly restoring a previously captured configuration could overwrite legitimate changes that occurred in the meantime.

The system must also account for:

- Conflicting routines.
- Rapidly changing conditions.
- Temporary device disconnections.
- Unavailable preferred outputs.
- Manual overrides and their lifetime.
- Feedback loops between routing changes and context detection.
- Unintentional playback through shared speakers.
- Automation repeatedly undoing manual user actions.

Manual decisions must take precedence over automation, subject to physical device availability and explicitly configured safety behavior.

## 10. Explainability and User Control

Every automated decision should be understandable and traceable.

The user should be able to determine:

- What changed.
- Why it changed.
- Which conditions were satisfied.
- Which routine or preference caused the change.
- Which competing decisions were overridden.
- How to undo or prevent the behavior.

Automated changes should be reversible wherever possible.

Undoing an automated action must not immediately trigger the same action again.

Users should be able to pause individual routines or automation globally without disabling the underlying mixer.

A simulation or dry-run mode could evaluate context and routines without applying real audio changes.

This would complement AnniAudio's existing diagnostics, sandbox and testing philosophy.

## 11. Conceptual Architecture

The proposed architecture separates decision-making from audio execution.

```text
Observable system state
          |
          v
   Context representation
          |
          v
+----------------------------+
|    Unified logic engine    |
|                            |
| Preferences                |
| Scenes                     |
| Routines                   |
| Manual overrides           |
| Conflict resolution        |
+----------------------------+
          |
          v
   Effective configuration
          |
          v
  Existing AnniAudio engine
```

The logic engine determines what should happen.

The existing audio engine remains responsible for executing routing, volume, mute, DSP and device-management operations.

Simple and advanced configuration interfaces should ultimately interact with the same underlying decision model.

The decision-making layer should ideally be independently testable using simulated context, without requiring real audio devices or playback for every test.

It must not compromise real-time audio processing, introduce unnecessary resource consumption or create a competing routing model.

The exact architectural boundaries, data model and execution mechanism remain open for technical discussion.

## 12. Design Principles

- **Deterministic:** No AI or LLM dependency.
- **Optional complexity:** Advanced capabilities must not complicate basic usage.
- **User ownership:** Automation never takes control away from the user.
- **Conservative defaults:** Do not assume intent when context is ambiguous.
- **Progressive configuration:** Personalization should emerge naturally through usage.
- **Unified architecture:** Avoid separate logic systems for different user types.
- **Explainable behavior:** Every automatic decision should have a clear reason.
- **Reversible behavior:** Users must be able to undo, pause or disable automation.
- **Privacy:** Context processing should remain local.
- **Reliability:** Automation must not undermine the stability of the existing mixer.
- **Performance:** Context evaluation must not interfere with real-time audio processing.
- **Explicit consent:** Permanent routines and potentially intrusive behavior require approval.

## 13. Potential Development Progression

A possible incremental progression is:

1. Preferred outputs and configurable fallback behavior.
2. Partial scenes and temporary overrides.
3. Deterministic device and application-based routines.
4. Contextual suggestions and routine templates.
5. Compound conditions and conflict resolution.
6. Pattern-based routine suggestions and configuration through everyday usage.

This progression is conceptual. Technical dependencies may require a different implementation order.

No versions or release commitments have been established.

The current 0.13 polish campaign should remain focused on reliability, maintainability and the existing foundation.

## 14. Open Questions for Technical Discussion

- How much of the required context is already available and reliable within the existing engine?
- How should inactive, active and playing states be formally defined?
- How should unknown, transitional or unavailable states be represented?
- How should preferences, scenes, routines and overrides share a unified configuration model?
- Should routines be event-driven, state-driven or a combination of both?
- How should conflicts be resolved deterministically?
- How should manual overrides expire or be released?
- How should context changes be stabilized to avoid rapid switching?
- How can routing changes be applied consistently without introducing partial or invalid configurations?
- How should the system avoid feedback loops caused by its own actions?
- How can the existing scene implementation evolve without introducing unnecessary architectural duplication?
- How should configuration complexity be exposed through the GUI, TUI and API?
- How can suggestions remain useful without becoming intrusive?
- How can the entire decision-making layer be tested independently?
- Which foundations, if any, should be considered before 1.0?

## 15. Long-Term Product Goal

A user should be able to install AnniAudio, configure their essential audio devices and begin using it immediately.

Over time, they can personalize its behavior through preferences, scenes, routines and ordinary interactions.

A casual user should never need to open an advanced rule editor.

A power user should be able to define sophisticated, context-dependent audio behavior without fighting restrictive defaults.

Ultimately, AnniAudio should become a system that users rarely need to actively manage, but can fully control whenever necessary.

The desired outcome is not merely an impressive automation feature. It is an everyday convenience that becomes difficult to give up once experienced.

> AnniAudio should adapt to the user's life, rather than requiring the user to adapt to their audio system.
