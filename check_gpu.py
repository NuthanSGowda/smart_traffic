"""Why isn't YOLO using my GPU?   python check_gpu.py [--model yolov8x.pt]
Run it with the SAME python/venv you start main.py with."""
import argparse, platform, shutil, subprocess, sys, time

ap = argparse.ArgumentParser()
ap.add_argument("--model", default=None, help="also time this model, e.g. yolov8x.pt")
args = ap.parse_args()

print(f"python      : {platform.python_version()}  ({sys.executable})")
if shutil.which("nvidia-smi"):
    out = subprocess.run(["nvidia-smi", "--query-gpu=name,driver_version,memory.total", "--format=csv,noheader"], capture_output=True, text=True).stdout.strip()
    print(f"nvidia-smi  : {out or 'no output'}")
else:
    print("nvidia-smi  : not found (NVIDIA driver not installed, or not on PATH)")
try:
    import torch
except ImportError:
    sys.exit("torch       : NOT INSTALLED in this python.  See the fix below.\n" + "pip install torch torchvision torchaudio --index-url https://download.pytorch.org/whl/cu128")
print(f"torch       : {torch.__version__}   built for CUDA: {torch.version.cuda or 'NONE (CPU-only build)'}")
ok = torch.cuda.is_available()
print(f"cuda usable : {ok}")
if ok:
    p = torch.cuda.get_device_properties(0)
    print(f"gpu         : {p.name}, {p.total_memory / 2**30:.1f} GB, compute capability {p.major}.{p.minor}")
    x = torch.randn(4096, 4096, device="cuda"); torch.cuda.synchronize(); t = time.time()
    for _ in range(10): x @ x
    torch.cuda.synchronize(); print(f"matmul test : ok ({(time.time() - t) * 100:.1f} ms per 4096x4096)")
else:
    print("\nDIAGNOSIS")
    if not torch.version.cuda:
        print(" - The installed torch is a CPU-only build. This is what 'pip install ultralytics' gives you on Windows, and a later\n"
              "   'pip install torch ... cu128' does NOTHING when torch is already installed (pip says 'already satisfied').")
    else:
        print(" - torch has CUDA support but cannot reach the GPU: update the NVIDIA driver (nvidia-smi must work), reboot, and make sure\n"
              "   you did not install torch in a different venv than the one you run.")
    print("FIX (in this python):\n"
          "   pip uninstall -y torch torchvision torchaudio\n"
          "   pip install torch torchvision torchaudio --index-url https://download.pytorch.org/whl/cu128\n"
          "   python check_gpu.py")
try:
    import ultralytics
    print(f"ultralytics : {ultralytics.__version__}")
    if args.model:
        from ultralytics import YOLO
        import numpy as np
        m = YOLO(args.model); img = np.zeros((640, 640, 3), np.uint8)
        dev = 0 if ok else "cpu"; m.predict(img, device=dev, verbose=False)
        t = time.time()
        for _ in range(20): m.predict(img, device=dev, half=ok, verbose=False)
        print(f"{args.model}: {(time.time() - t) / 20 * 1000:.0f} ms/frame on {'cuda:0' if ok else 'cpu'}")
except ImportError:
    print("ultralytics : not installed (pip install ultralytics)")
