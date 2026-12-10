import unittest

import numpy as np

from dubstudio.dubbing import GAP_SECONDS, MAX_VOICE_SPEED, SAMPLE_RATE, Timing, speech_windows, synthesize
from dubstudio.subtitles import Cue


class _Pipeline:
    """Kokoro falso: 1 segundo de fala por palavra, dividido pela velocidade."""

    def __init__(self):
        self.speeds = []

    def __call__(self, text, voice, speed):
        self.speeds.append(speed)
        seconds = len(text.split()) / speed
        yield None, None, np.zeros(int(seconds * SAMPLE_RATE), dtype=np.float32)


class SpeechWindowTests(unittest.TestCase):
    def test_line_can_use_pause_before_next(self):
        cues = [Cue(0.0, 0.3, "c5, c3."), Cue(2.0, 3.0, "Cc6."), Cue(3.0, 4.0, "fim")]
        windows = speech_windows(cues, total=10.0)
        self.assertAlmostEqual(windows[0], 2.0 - GAP_SECONDS)
        self.assertAlmostEqual(windows[1], 1.0)  # próxima fala começa colada: mantém a duração
        self.assertAlmostEqual(windows[2], 2.5)  # última: até 1,5 s depois do fim

    def test_last_line_stops_at_video_end(self):
        self.assertAlmostEqual(speech_windows([Cue(9.0, 9.5, "fim")], total=10.0)[0], 1.0)

    def test_timing_settings(self):
        cues = [Cue(0.0, 0.5, "a"), Cue(2.0, 3.0, "b")]
        self.assertEqual(speech_windows(cues, 10.0, Timing(use_pauses=False)), [0.5, 1.0])
        windows = speech_windows(cues, 10.0, {"gap_seconds": 0.5, "tail_seconds": 0.0})
        self.assertAlmostEqual(windows[0], 1.5)
        self.assertAlmostEqual(windows[1], 1.0)

    def test_overlapping_cues_keep_their_duration(self):
        windows = speech_windows([Cue(0.0, 2.0, "a"), Cue(1.5, 3.0, "b")])
        self.assertAlmostEqual(windows[0], 2.0)


class SynthesizeTests(unittest.TestCase):
    def test_fitting_speech_is_generated_once(self):
        pipeline = _Pipeline()
        audio = synthesize(pipeline, "uma duas", "pm_alex", 1.0, 3.0)
        self.assertEqual(pipeline.speeds, [1.0])
        self.assertEqual(len(audio), 2 * SAMPLE_RATE)

    def test_long_speech_is_regenerated_faster_up_to_limit(self):
        pipeline = _Pipeline()
        synthesize(pipeline, "um dois três quatro", "pm_alex", 1.0, 3.6)
        self.assertEqual(len(pipeline.speeds), 2)
        self.assertGreater(pipeline.speeds[1], 1.1)
        pipeline = _Pipeline()
        synthesize(pipeline, "um dois três quatro cinco seis", "pm_alex", 1.0, 2.0)
        self.assertAlmostEqual(pipeline.speeds[1], MAX_VOICE_SPEED)

    def test_custom_speed_limit(self):
        pipeline = _Pipeline()
        synthesize(pipeline, "um dois três quatro cinco seis", "pm_alex", 1.0, 2.0, max_speed=1.2)
        self.assertAlmostEqual(pipeline.speeds[1], 1.2)

    def test_user_speed_above_limit_is_not_regenerated(self):
        pipeline = _Pipeline()
        synthesize(pipeline, "um dois três quatro", "pm_alex", 1.4, 1.0)
        self.assertEqual(pipeline.speeds, [1.4])


if __name__ == "__main__":
    unittest.main()
