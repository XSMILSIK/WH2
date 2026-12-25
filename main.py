import ctypes
import sys
import os
import traceback

LOG_PATH = os.path.join(os.path.dirname(sys.executable), "esp_log.txt")

def log(msg):
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(str(msg) + "\n")
    except Exception:
        pass
    print(msg, flush=True)

log("=== START ===")

try:
    import pymem
    import pymem.process
    log("pymem imported OK")
except Exception as e:
    log("pymem import FAILED: " + str(e))
    log(traceback.format_exc())
    input("Press Enter to exit...")
    sys.exit(1)

try:
    import tkinter as tk
    log("tkinter imported OK")
except Exception as e:
    log("tkinter import FAILED: " + str(e))
    log(traceback.format_exc())
    input("Press Enter to exit...")
    sys.exit(1)

PROCESS_NAME = "cs2.exe"
OFFSETS = {
    "dwEntityList": 0x1A26C00,
    "dwLocalPlayerPawn": 0x173A6E8,
    "dwViewMatrix": 0x1A0F1D0,
}
ENT = {
    "m_iHealth": 0x344,
    "m_iTeamNum": 0x3E3,
    "m_lifeState": 0x338,
    "m_pGameSceneNode": 0x328,
    "m_vecAbsOrigin": 0xDC,
}
SCREEN_WIDTH = 1920
SCREEN_HEIGHT = 1080
COLOR_ENEMY = "#00FF00"
COLOR_TEAM = "#FF0000"

class ViewMatrix:
    def __init__(self, data):
        self.m = data
    def world_to_screen(self, x, y, z):
        m = self.m
        w = m[12] * x + m[13] * y + m[14] * z + m[15]
        if w < 0.01:
            return None
        sx = (m[0] * x + m[1] * y + m[2] * z + m[3]) / w
        sy = (m[4] * x + m[5] * y + m[6] * z + m[7]) / w
        px = (sx + 1.0) * 0.5 * SCREEN_WIDTH
        py = (1.0 - sy) * 0.5 * SCREEN_HEIGHT
        return px, py

def read_matrix(pm, base):
    try:
        raw = pm.read_bytes(base + OFFSETS["dwViewMatrix"], 64)
        vals = []
        for i in range(0, 64, 4):
            vals.append(ctypes.c_float.from_buffer_copy(raw[i:i + 4]).value)
        return ViewMatrix(vals)
    except Exception as e:
        log("read_matrix error: " + str(e))
        return None

def read_entities(pm, base, local_pawn):
    result = []
    try:
        list_ptr = pm.read_longlong(base + OFFSETS["dwEntityList"])
    except Exception as e:
        log("entitylist error: " + str(e))
        return result
    if not list_ptr:
        return result
    for i in range(1, 65):
        try:
            chunk = pm.read_longlong(list_ptr + 8 * (i >> 9) + 0x10)
            if not chunk:
                continue
            pawn = pm.read_longlong(chunk + 0x78 * (i & 0x1FF))
            if not pawn or pawn == local_pawn:
                continue
            health = pm.read_int(pawn + ENT["m_iHealth"])
            team = pm.read_int(pawn + ENT["m_iTeamNum"])
            life = pm.read_uchar(pawn + ENT["m_lifeState"])
            if health <= 0 or health > 100 or life != 0:
                continue
            scene = pm.read_longlong(pawn + ENT["m_pGameSceneNode"])
            if not scene:
                continue
            raw = pm.read_bytes(scene + ENT["m_vecAbsOrigin"], 12)
            ox = ctypes.c_float.from_buffer_copy(raw[0:4]).value
            oy = ctypes.c_float.from_buffer_copy(raw[4:8]).value
            oz = ctypes.c_float.from_buffer_copy(raw[8:12]).value
            result.append({"pos": (ox, oy, oz), "health": health, "team": team})
        except Exception:
            continue
    return result

class Overlay:
    def __init__(self, root):
        self.root = root
        self.root.attributes("-topmost", True)
        self.root.attributes("-transparentcolor", "black")
        self.root.overrideredirect(True)
        self.root.geometry(str(SCREEN_WIDTH) + "x" + str(SCREEN_HEIGHT) + "+0+0")
        self.canvas = tk.Canvas(root, bg="black", highlightthickness=0)
        self.canvas.pack(fill=tk.BOTH, expand=True)
    def draw(self, boxes):
        self.canvas.delete("all")
        for x, y, w, h, color in boxes:
            self.canvas.create_rectangle(x, y, x + w, y + h, outline=color, width=2)
        self.root.update_idletasks()

def main():
    log("Attaching to " + PROCESS_NAME + " ...")
    try:
        pm = pymem.Pymem(PROCESS_NAME)
        log("Attached OK, pid=" + str(pm.process_id))
    except Exception as e:
        log("Attach FAILED: " + str(e))
        log("Is CS2 running? Are you running as admin?")
        input("Press Enter to exit...")
        return
    try:
        module = pymem.process.module_from_name(pm.process_handle, PROCESS_NAME)
        base = module.lpBaseOfDll
        log("Base address: 0x" + format(base, "X"))
    except Exception as e:
        log("Module lookup FAILED: " + str(e))
        input("Press Enter to exit...")
        return

    log("Creating overlay window...")
    root = tk.Tk()
    overlay = Overlay(root)
    log("Overlay ready. Entering loop.")

    tick_count = [0]

    def tick():
        boxes = []
        try:
            local_pawn = pm.read_longlong(base + OFFSETS["dwLocalPlayerPawn"])
            if tick_count[0] % 120 == 0:
                log("local_pawn=0x" + format(local_pawn, "X"))
            if local_pawn:
                local_team = pm.read_int(local_pawn + ENT["m_iTeamNum"])
                vm = read_matrix(pm, base)
                if vm:
                    ents = read_entities(pm, base, local_pawn)
                    if tick_count[0] % 120 == 0:
                        log("entities found: " + str(len(ents)))
                    for ent in ents:
                        ox, oy, oz = ent["pos"]
                        head = vm.world_to_screen(ox, oy, oz + 72)
                        feet = vm.world_to_screen(ox, oy, oz)
                        if head and feet:
                            x1, y1 = head
                            x2, y2 = feet
                            w = abs(x2 - x1) + 40
                            h = abs(y2 - y1)
                            color = COLOR_ENEMY if ent["team"] != local_team else COLOR_TEAM
                            boxes.append((x1 - w / 2, y1, w, h, color))
        except Exception as e:
            log("tick error: " + str(e))
        overlay.draw(boxes)
        tick_count[0] += 1
        root.after(16, tick)

    tick()
    root.mainloop()

if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        log("FATAL: " + str(e))
        log(traceback.format_exc())
        input("Press Enter to exit...")