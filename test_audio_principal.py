import json
import os
import subprocess
import tempfile
import unittest

import dublar


class AudioPrincipalTest(unittest.TestCase):
    def test_escolha_define_primeira_faixa_e_unico_padrao(self):
        with tempfile.TemporaryDirectory() as pasta:
            video = os.path.join(pasta, 'original.mp4')
            voz = os.path.join(pasta, 'voz.wav')
            subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'color=size=32x32:rate=1:duration=1', '-f', 'lavfi', '-i', 'sine=frequency=440:duration=1', '-f', 'lavfi', '-i', 'sine=frequency=550:duration=1', '-map', '0:v', '-map', '1:a', '-map', '2:a', '-c:v', 'mpeg4', '-c:a', 'aac', '-disposition:a:0', '0', '-disposition:a:1', 'default', video], check=True)
            subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'sine=frequency=880:duration=1', voz], check=True)
            for escolha, primeiro, quantidade in [('portugues', 'por', 3), ('original', 'und', 3), ('somente_portugues', 'por', 1)]:
                with self.subTest(escolha=escolha):
                    saida = os.path.join(pasta, 'saida_' + escolha + '.mp4')
                    dublar.gerar_video(video, voz, saida, audio_principal=escolha)
                    dados = subprocess.check_output(['ffprobe', '-v', 'error', '-select_streams', 'a', '-show_entries', 'stream_disposition=default:stream_tags=language', '-of', 'json', saida])
                    faixas = json.loads(dados)['streams']
                    self.assertEqual(len(faixas), quantidade)
                    self.assertEqual(faixas[0].get('tags', {}).get('language', 'und'), primeiro)
                    self.assertEqual([f['disposition']['default'] for f in faixas], [1] + [0] * (quantidade - 1))


if __name__ == '__main__':
    unittest.main()
