import json
from pathlib import Path
import numpy as np
from PIL import Image

root = Path("demo").resolve()
root.mkdir(exist_ok=False)
files = []
for i in range(3):
    pixels = np.full((256, 384, 3), 12, dtype=np.uint8)
    x = 70 + 20*i
    pixels[80:85, x:x+5] = 220
    path = root / f"{i}.png"
    Image.fromarray(pixels).save(path)
    files.append(str(path))
raw = {
    "workflow": "startrail",
    "inputs": {"fnames": files},
    "routes": {"mode": "fifo"},
    "configs": {"output_filename": str(root / "trail.png"), "output_dtype": "uint16"}
}
(root / "request.json").write_text(json.dumps(raw, indent=2), encoding="utf-8")
print(root)
