"""本地识别图文素材和成图。Windows 使用已安装的中文 OCR。"""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile


def recognize(paths: list[Path]) -> list[str]:
    if not paths:
        return []
    if os.name != 'nt':
        if not shutil.which('tesseract'):
            raise ValueError('本机缺少中文文字识别，请提供图文正文。')
        return [subprocess.run(['tesseract', str(p), 'stdout', '-l', 'chi_sim'], capture_output=True,
                               text=True, encoding='utf-8', timeout=60, check=True).stdout.strip() for p in paths]
    from PIL import Image, ImageOps
    with tempfile.TemporaryDirectory(prefix='easel-ocr-') as temp:
        files = []
        for idx, path in enumerate(paths):
            with Image.open(path) as im:
                img = ImageOps.exif_transpose(im).convert('RGB')
                img.thumbnail((2400, 2400))
                filename = Path(temp) / f'{idx}.png'
                img.save(filename)
                files.append(str(filename))
        request = Path(temp) / 'pages.json'
        request.write_text(json.dumps(files, ensure_ascii=False), encoding='utf-8')
        script = Path(__file__).with_suffix('.ps1')
        proc = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
                               '-File', str(script), '-ListPath', str(request)], capture_output=True,
                              text=True, encoding='utf-8', errors='replace', timeout=45 + 10 * len(paths),
                              creationflags=subprocess.CREATE_NO_WINDOW)
        if proc.returncode:
            raise ValueError('本机中文 OCR 未完成，请检查中文识别组件。')
        texts = json.loads(proc.stdout.strip().lstrip('\ufeff'))
        if not isinstance(texts, list) or len(texts) != len(paths):
            raise ValueError('识别页数不完整。')
        return [re.sub(r'(?<=[\u3400-\u9fff])\s+|\s+(?=[\u3400-\u9fff])', '', t).strip() for t in texts]
