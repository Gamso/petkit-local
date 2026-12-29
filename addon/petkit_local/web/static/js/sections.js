import { esc } from './core.js';
import { controlRow } from './entities.js';

// ---------------- A device's settings, by subject ----------------
// A Dual-Hopper has some twenty-five switches and numbers, and one card of them
// in the server's order says nothing about which belong together.
//
// One table for every model: a section shows the settings the device has and
// disappears when it has none. `[key, [keys]]` puts settings under the one they
// only matter with. A key named nowhere here still shows, under "Other": a
// setting added on the server must never vanish from the panel for want of a
// line in this file.
const SECTIONS = [
  [
    'Meals',
    [
      'feeding_schedule_active',
      'hopper1_portions',
      'hopper2_portions',
      'surplus_level',
      'food_warn',
    ],
  ],
  [
    'Cleaning',
    [
      ['auto_work', ['cleaning_delay', 'avoid_repeat', 'cleaning_interval']],
      'fixed_time_clear',
      'deep_clean',
      'disturb_mode',
      'downpos',
      'bury',
      'kitten',
      'underweight',
      'sand_type',
      'sand_saving',
    ],
  ],
  ['Deodorizing', ['auto_spray', 'fixed_time_spray', 'deep_spray']],
  [
    'Water',
    [
      ['flow_mode', ['fountain_time', 'sleep_time']],
      ['auto_refill', ['refill_disturb_mode']],
      ['auto_water_change', ['water_change_cycle']],
      ['auto_flush', ['flush_cycle']],
      'heater',
      'w5_smart_work',
      'w5_smart_sleep',
      'ctw3_smart_work',
      'ctw3_smart_sleep',
      'ctw3_energy_interval',
      'ctw3_sleep_time',
    ],
  ],
  [
    'Sounds',
    [
      'volume',
      'feed_sound',
      ['voice_dispense', ['selected_sound']],
      ['voice_prompt', ['voice_language', 'voice_disturb_mode']],
      'sound',
    ],
  ],
  [
    'Camera',
    [
      'camera',
      ['microphone', ['micro_light']],
      'night_vision',
      'light_assist',
      'toilet_light',
      'camera_light',
      'smart_frame',
      'time_display',
      'video_timestamp',
      ['home_mode', ['camera_inward', 'camera_off', 'no_sound']],
    ],
  ],
  [
    'What it detects',
    [
      'ai_recognition',
      'pet_detection',
      'eat_detection',
      'drink_detection',
      'toilet_detection',
      'move_detection',
      'wander_detection',
      'yowling_detection',
      'ph_detection',
    ],
  ],
  ['What it records', ['camera_upload', 'eat_video', 'feed_picture']],
  [
    'Buttons and lights',
    [
      ['child_lock', ['click_ok']],
      'display',
      'indicator_light',
      'k3_light',
      'w5_brightness',
      'water_level_disturb_mode',
      'clean_water_lack_light',
      'clean_water_empty_light',
      'waste_water_full_light',
    ],
  ],
];

//: One line under a name that does not say enough by itself, in the phone app's
//: words. A setting whose effect nobody has confirmed has none.
const NOTES = {
  auto_work: 'Cleans after each visit, once the delay has passed.',
  cleaning_delay: 'How long after a visit the cleaning starts.',
  avoid_repeat: 'Skips a cleaning when the last one was too recent.',
  cleaning_interval: 'How recent a cleaning must be for the next one to be skipped.',
  fixed_time_clear: 'Cleans at the times on the Schedule page, visits or not.',
  fixed_time_spray: 'Deodorizes at the times of the deodorizing schedule.',
  feeding_schedule_active: 'Off pauses the meals without deleting them.',
  hopper1_portions: 'What hopper 1 gives when you feed by hand.',
  hopper2_portions: 'What hopper 2 gives when you feed by hand.',
  surplus_level:
    'Skips a scheduled meal while the bowl is still this full: less is from 30, moderate from 60, full from 80, on the scale of Bowl Surplus.',
  food_warn: 'Warns when the food runs low.',
  voice_dispense: 'Plays a sound when a meal is served, to call your pet.',
  selected_sound: 'The number of the uploaded sound to play.',
  voice_prompt: 'Spoken messages from the device.',
  voice_disturb_mode: 'Mutes the spoken messages during the quiet hours.',
  flow_mode: 'All the time, in cycles, or when a pet comes near.',
  fountain_time: 'In intermittent mode, how long the water runs.',
  sleep_time: 'In intermittent mode, how long it rests between runs.',
  auto_refill: 'Refills the bowl from the clean water tank.',
  refill_disturb_mode: 'No refill during the quiet hours.',
  auto_water_change: 'Drains and refills the water on a schedule.',
  water_change_cycle: 'Every how many days.',
  auto_flush: 'Drains and flushes on a schedule.',
  flush_cycle: 'Every how many days.',
  w5_smart_work: 'In smart mode, how long the pump runs.',
  w5_smart_sleep: 'In smart mode, how long the pump rests.',
  ctw3_smart_work: 'In intermittent mode, how long the pump runs.',
  ctw3_smart_sleep: 'In intermittent mode, how long the pump rests.',
  ctw3_energy_interval: 'On battery, how long the pump runs before it sleeps.',
  ctw3_sleep_time: 'On battery, how long the pump sleeps between runs.',
  micro_light: 'The light that shows the microphone is on.',
  smart_frame: 'Keeps the pet framed as it moves.',
  time_display: 'Shows the date and time on the video.',
  video_timestamp: 'Shows the date and time on the video.',
  ai_recognition: 'Tells your pets apart by their face, from the photos on the Pets page.',
  move_detection: 'Any movement in front of the camera.',
  camera_upload: 'Sends videos and photos to this server.',
  child_lock: 'Locks the buttons on the device.',
  click_ok: 'A double press on OK still works while the buttons are locked.',
  water_level_disturb_mode: 'Keeps the signal lights off during the quiet hours.',
  clean_water_lack_light: 'Lights up when the clean water runs low.',
  clean_water_empty_light: 'Lights up when the clean water tank is empty.',
  waste_water_full_light: 'Lights up when the waste water tank is full.',
};
//: The same key means something else on another kind of device.
const LITTER_NOTES = { disturb_mode: 'No automatic cleaning during the quiet hours.' };

/** `controls` sorted into `[{title, rows: [{e, under}]}]`, every one exactly once. */
function sectionsOf(controls, d) {
  const left = new Map(controls.map(e => [e.key, e]));
  const take = (key, under) => {
    const e = left.get(key);
    left.delete(key);
    return e ? [{ e, under }] : [];
  };
  const out = SECTIONS.map(([title, keys]) => ({
    title,
    rows: keys.flatMap(entry => {
      const [key, children] = Array.isArray(entry) ? entry : [entry, []];
      // Quiet hours of a feeder or a fountain have nothing to do with cleaning.
      if (key === 'disturb_mode' && !d.is_litter) return [];
      const parent = take(key, false);
      // Without its parent a setting stands on its own.
      return [...parent, ...children.flatMap(c => take(c, parent.length > 0))];
    }),
  }));
  const last = out.find(s => s.title === 'Buttons and lights');
  last.rows.push(...take('disturb_mode', false));
  out.push({ title: 'Other', rows: [...left.values()].map(e => ({ e, under: false })) });
  return out;
}

const noteOf = (e, d) => (d.is_litter && LITTER_NOTES[e.key]) || NOTES[e.key] || '';

/** One card per section. `extra` adds ready-made rows to one: `{title: {help, rows}}`. */
function sectionCards(controls, d, kind, extra = {}) {
  return sectionsOf(controls, d)
    .map(({ title, rows }) => {
      const more = extra[title] || { help: '', rows: '' };
      const html =
        rows
          .map(({ e, under }) => {
            const row = controlRow(d.id, e, kind, noteOf(e, d));
            return under ? `<div class="under">${row}</div>` : row;
          })
          .join('') + more.rows;
      return html
        ? `<div class="card"><h3>${esc(title)}${more.help}</h3><div class="setlist">${html}</div></div>`
        : '';
    })
    .join('');
}

export { sectionsOf, sectionCards };
