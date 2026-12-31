# Pets

How petkit-local knows which cat it was: by its face, or by its weight.

![The Pets page: meals, visits, weight and photos of each cat](../assets/panel-pets.png)

## Recognition by the camera

A camera that recognises pets on its own asks for the pets to look for, with
a reference photo of each, when it starts; some models also do about once an
hour. When you change a pet or a photo, petkit-local asks the camera to fetch
them at once. With proxy mode off it is given the pets on the **Pets** tab. With proxy mode on, **Settings →
Pets for recognition** chooses:

- **PetKit** (the default): the pets and photos in PetKit's app, relayed from
  the cloud. The photos are served from this app, shrunk to the 224×224 the
  camera expects.
- **petkit-local**: the pets on the Pets tab, as with proxy mode off. That
  request is then answered here and not forwarded to PetKit at all. The
  detection thresholds are still PetKit's.

The choice is shown only while proxy mode is on, takes effect at each
camera's next request for its pets (restart the camera to have it ask now),
and survives a restart of petkit-local. The phone app can
read and change it too (`/app/v1/settings/pets-source`).

**What the camera already learned is replaced, not merged.** It keeps the
faces it extracted from the last photos it was given (in `/system/feature.bin`)
and recognises against them until its next request, then replaces them with
the new set. A pet with no photo on the Pets tab, or not assigned to that
device, is not recognised once you switch to petkit-local, so give each pet a
photo first — **Import from PetKit** on the Pets tab brings PetKit's pets and
photos across.

**History keeps its names.** A camera on PetKit's pets reports PetKit's pet
id; on petkit-local's, this app's. A pet brought across with *Import from
PetKit* answers to both, so visits recorded before and after the switch land
on the same pet. A pet created here by hand answers only to its own id: to have
older visits named, bind PetKit's id to it on the Pets tab.

## Telling two cats apart by weight

A litter box that cannot say who visited — one with no camera, or a visit the
camera did not recognise — has its visits matched to a pet by weight. On the
**Pets** tab, click a pet's weight and enter it once, in kilograms.

- **The weight is then learned.** Each pet's reference weight follows the
  median of the last 7 visits credited to it, so a cat that gains or loses
  weight keeps being recognised without anyone re-entering anything. The
  learned value is used once 3 visits stand behind it. The weight you entered
  is kept beside it, and the card shows both and which one is in use. **Reset
  learned** goes back to the entered weight; so does typing a new one.
- **Only a visit that was credited teaches anything** — one the box itself
  named, or one that matched a single pet clearly. A visit that could be either
  cat's stays unnamed, and no pet's weight moves because of it. Two cats that
  end up weighing the same therefore stop being told apart; they do not start
  trading visits.
- **Two thresholds** on the same tab adjust the match. *Tolerance* (15% of the
  pet's weight, never less than 500 g) is how far a visit may be from a pet;
  raise it if a cat's visits often stay unnamed. *Ambiguity margin* (300 g) is
  how much nearer the best pet must be than the next; raise it if two cats of
  similar weight get each other's visits.

Each pet also has a **Weight** sensor in Home Assistant: the same median of its
last 7 weighed visits, in grams, suitable for a long-term graph.
