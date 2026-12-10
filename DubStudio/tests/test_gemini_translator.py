import types
import unittest
from unittest.mock import patch

from dubstudio.gemini_translator import _extract_json, translate_cues_gemini
from dubstudio.subtitles import Cue


class _Models:
    def generate_content(self, **kwargs):
        return types.SimpleNamespace(text='[{"id":0,"text":"Olá."},{"id":1,"text":"Como você está?"}]')


class GeminiTranslationTests(unittest.TestCase):
    def test_json_markdown_is_accepted(self):
        result = _extract_json('```json\n[{"id": 0, "text": "Oi"}]\n```')
        self.assertEqual(result[0]["text"], "Oi")

    def test_translation_preserves_timecodes(self):
        fake_client = types.SimpleNamespace(models=_Models())
        cues = [Cue(1.2, 2.3, "Hola."), Cue(2.5, 4.0, "¿Cómo estás?")]
        with patch("google.genai.Client", return_value=fake_client):
            result = translate_cues_gemini(cues, "es", "fake-key", lambda _: None)
        self.assertEqual([(c.start, c.end) for c in result], [(1.2, 2.3), (2.5, 4.0)])
        self.assertEqual(result[1].text, "Como você está?")


if __name__ == "__main__":
    unittest.main()
