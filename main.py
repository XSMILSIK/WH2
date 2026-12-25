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
SCENE = {
    "m_modelState": 0x160,
    "m_boneArrayOffset": 0x80,
    "boneStride": 32,
    "maxBones": 32,
}

# Bone index map for CS2
BONE_HEAD = 6
BONE_NECK = 5
BONE_PELVIS = 0

BONE_PAIRS = [
    (0, 1), (1, 2), (2, 3), (3, 4), (4, 5), (5, 6),
    (4, 7), (7, 8), (8, 9), (9, 10),
    (4, 11), (11, 12), (12, 13), (13, 14),
    (0, 15), (15, 16), (16, 17),
    (0, 18), (18, 19), (19, 20),
]

SCREEN_WIDTH = 1920
SCREEN_HEIGHT = 1080
COLOR_ENEMY = "#00FF00"
COLOR_TEAM = "#FF0000"
LINE_WIDTH = 2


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


def read_bones(pm, pawn):
    try:
        scene = pm.read_longlong(pawn + ENT["m_pGameSceneNode"])
        if not scene:
            return None
        model_state = scene + SCENE["m_modelState"]
        bone_arr = pm.read_longlong(model_state + SCENE["m_boneArrayOffset"])
        if not bone_arr:
            return None
        bones = []
        stride = SCENE["boneStride"]
        for i in range(SCENE["maxBones"]):
            raw = pm.read_bytes(bone_arr + i * stride, 12)
            bx = ctypes.c_float.from_buffer_copy(raw[0:4]).value
            by = ctypes.c_float.from_buffer_copy(raw[4:8]).value
            bz = ctypes.c_float.from_buffer_copy(raw[8:12]).value
            bones.append((bx, by, bz))
        return bones
    except Exception:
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
            bones = read_bones(pm, pawn)
            if not bones:
                continue
            result.append({"bones": bones, "health": health, "team": team})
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

    def draw(self, lines):
        self.canvas.delete("all")
        for x1, y1, x2, y2, color in lines:
            self.canvas.create_line(x1, y1, x2, y2, fill=color, width=LINE_WIDTH)
        self.root.update_idletasks()


def build_skeleton_lines(bones, vm, color):
    screen_pts = []
    for bx, by, bz in bones:
        pt = vm.world_to_screen(bx, by, bz)
        screen_pts.append(pt)
    lines = []
    for a, b in BONE_PAIRS:
        if a >= len(screen_pts) or b >= len(screen_pts):
            continue
        pa = screen_pts[a]
        pb = screen_pts[b]
        if not pa or not pb:
            continue
        lines.append((pa[0], pa[1], pb[0], pb[1], color))
    return lines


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
        lines = []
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
                        color = COLOR_ENEMY if ent["team"] != local_team else COLOR_TEAM
                        lines.extend(build_skeleton_lines(ent["bones"], vm, color))
        except Exception as e:
            log("tick error: " + str(e))
        overlay.draw(lines)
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
