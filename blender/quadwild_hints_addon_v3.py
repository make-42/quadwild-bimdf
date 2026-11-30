bl_info = {
    "name": "QuadWild Bi-MDF Remesher (with soft hints)",
    "author": "ontake",
    "version": (0, 2, 0),
    "blender": (5, 0, 0),
    "location": "Properties > Object > QuadWild",
    "description": "Run a patched quadwild-bimdf on an object, guided by grease pencil strokes",
    "category": "Object",
}

import bpy
import bmesh
import array
import glob
import math
import os
import shutil
import subprocess
import tempfile
from mathutils import Vector
from bpy.props import (BoolProperty, EnumProperty, FloatProperty, IntProperty,
                       PointerProperty, StringProperty)

ADDON_ID = __package__ or __name__
MARK = "quadwild_result"  # custom prop on result objects: name of source object


# ----------------------------------------------------------------------------
# Preferences (executable path)
# ----------------------------------------------------------------------------
class QWPrefs(bpy.types.AddonPreferences):
    bl_idname = ADDON_ID

    executable: StringProperty(
        name="quadwild executable", subtype='FILE_PATH',
        description="Path to the patched `quadwild` binary (leave empty to search PATH)")
    working_dir: StringProperty(
        name="Working directory", subtype='DIR_PATH',
        description="Directory to run quadwild in. It must contain the `config/` folder "
                    "(and quad_from_patches) as in the build dir. Empty = executable's folder")
    keep_files: BoolProperty(
        name="Keep temp files", default=False,
        description="Keep the temporary export/output folder (useful for debugging)")

    def draw(self, context):
        col = self.layout.column()
        col.prop(self, "executable")
        col.prop(self, "working_dir")
        col.prop(self, "keep_files")


def prefs():
    return bpy.context.preferences.addons[ADDON_ID].preferences


def resolve_exe():
    p = bpy.path.abspath(prefs().executable) if prefs().executable else ""
    if p and os.path.isdir(p):
        for n in ("quadwild", "quadwild.exe"):
            if os.path.isfile(os.path.join(p, n)):
                return os.path.join(p, n)
    if p and os.path.isfile(p):
        return p
    return shutil.which("quadwild") or ""


# ----------------------------------------------------------------------------
# Per-object settings
# ----------------------------------------------------------------------------
def gp_poll(self, obj):
    return obj.type == 'GREASEPENCIL'


class QWSettings(bpy.types.PropertyGroup):
    guide: PointerProperty(name="Guide", type=bpy.types.Object, poll=gp_poll,
                           description="Grease pencil object whose strokes become soft hints")
    use_guide: BoolProperty(name="Use guide strokes", default=True)
    stop_step: EnumProperty(
        name="Stop after", default='3',
        items=[('1', "1: Remesh + field", ""), ('2', "2: Tracing", ""),
               ('3', "3: Quadrangulation", "")])
    do_remesh: BoolProperty(name="Initial remesh", default=True)
    sharp_angle: FloatProperty(name="Sharp angle", default=35.0, min=0, max=180,
                               description="Feature detection angle threshold (degrees)")
    alpha: FloatProperty(name="Alpha", default=0.01, min=0, max=1, precision=3,
                         description="Isotropy vs. patch-alignment balance")
    scale_fact: FloatProperty(name="Scale factor", default=1.0, min=0.01, soft_max=20,
                              description="Target quad size / density control")
    use_marked_sharp: BoolProperty(
        name="Export sharp edges", default=False,
        description="Write edges marked sharp into a .sharp file (format is "
                    "experimental; verify against your quadwild build)")
    # hint options
    project_to_surface: BoolProperty(
        name="Project hints to surface", default=True,
        description="Snap stroke samples to the source mesh in Blender. When off, keep their drawn positions; QuadWild still maps nearby samples to mesh faces using Hint radius")
    hint_gain: FloatProperty(name="Hint gain", default=1.0, min=0, soft_max=100,
                             description="Global multiplier for hint weights (tune this)")
    hint_radius: FloatProperty(name="Hint radius", default=3.0, min=0.1, soft_max=20,
                               description="Influence radius in average edge lengths (also controls how far off-surface hints can be)")
    strength: FloatProperty(name="Strength", default=1.0, min=0, max=1,
                            description="Base strength of every stroke sample")
    strength_from_pressure: BoolProperty(
        name="Multiply by point opacity", default=False,
        description="Multiply strength by the stroke point opacity")
    sample_spacing: FloatProperty(
        name="Sample spacing", default=0.0, min=0, unit='LENGTH',
        description="Distance between resampled hints in object units (0 = bbox diagonal / 100)")
    result_name: StringProperty(name="Result suffix", default="_quad")


# ----------------------------------------------------------------------------
# Export helpers
# ----------------------------------------------------------------------------
def export_mesh(context, obj, path, sharp_path=None):
    """Write evaluated, triangulated mesh as OBJ (object-local coords)."""
    dg = context.evaluated_depsgraph_get()
    ev = obj.evaluated_get(dg)
    me = ev.to_mesh()
    bm = bmesh.new()
    bm.from_mesh(me)
    ev.to_mesh_clear()
    bmesh.ops.triangulate(bm, faces=bm.faces[:])
    bm.verts.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    with open(path, "w") as f:
        for v in bm.verts:
            f.write("v %.9g %.9g %.9g\n" % tuple(v.co))
        for fc in bm.faces:
            f.write("f %d %d %d\n" % tuple(v.index + 1 for v in fc.verts))
    n_sharp = 0
    if sharp_path:
        lines = []
        for fc in bm.faces:
            for i, loop in enumerate(fc.loops):
                e = loop.edge
                # sharp = marked smooth==False; skip boundary edges
                if (not e.smooth) and len(e.link_faces) == 2:
                    lines.append("%d,%d,%d" % (1 if e.is_convex else 0, fc.index, i))
        # each edge appears in two faces; the format expects one entry per edge side
        # that QuadWild resolves itself, so we keep only one side
        seen, uniq = set(), []
        for ln in lines:
            t, fi, ei = map(int, ln.split(","))
            fc = bm.faces[fi]
            key = fc.loops[ei].edge.index
            if key not in seen:
                seen.add(key)
                uniq.append(ln)
        n_sharp = len(uniq)
        if n_sharp:
            with open(sharp_path, "w") as f:
                f.write("%d\n" % n_sharp)
                f.write("\n".join(uniq) + "\n")
    bm.free()
    return n_sharp


def iter_guide_polylines(gp_obj):
    """Yield (list of world-space Vector, list of weights 0..1) per stroke.
    Uses the Grease Pencil v3 API (the only one in Blender 5.x)."""
    gp = gp_obj.data
    mw = gp_obj.matrix_world
    for layer in gp.layers:
        if layer.hide:
            continue
        for frame in layer.frames:
            for stroke in frame.drawing.strokes:
                pts = stroke.points
                yield ([mw @ p.position for p in pts],
                       [max(0.0, min(1.0, p.opacity)) for p in pts])


def resample(points, weights, spacing):
    """Resample a polyline at equal arc-length steps; returns [(pos, w)]."""
    if len(points) < 2:
        return []
    out = []
    carry = 0.0
    out.append((points[0].copy(), weights[0]))
    for a, b, wa, wb in zip(points, points[1:], weights, weights[1:]):
        seg = (b - a).length
        if seg < 1e-12:
            continue
        d = spacing - carry
        while d <= seg:
            t = d / seg
            out.append((a.lerp(b, t), wa + (wb - wa) * t))
            d += spacing
        carry = seg - (d - spacing)
    if (out[-1][0] - points[-1]).length > spacing * 0.25:
        out.append((points[-1].copy(), weights[-1]))
    return out


def mesh_diagonal(me):
    n = len(me.vertices)
    if n == 0:
        return 1.0
    co = array.array('f', [0.0]) * (n * 3)
    me.vertices.foreach_get("co", co)
    d = 0.0
    for k in range(3):
        c = co[k::3]
        d += (max(c) - min(c)) ** 2
    return math.sqrt(d) or 1.0


def write_hints(context, obj, st, path):
    """Write `x y z dx dy dz w` hint rows in exported OBJ-local coordinates.

    If project_to_surface is enabled, Blender snaps each sample to the source
    mesh and computes its tangent in the local surface plane. If disabled,
    sample positions and stroke tangents are kept as drawn; QuadWild's C++ hint
    mapper then associates nearby samples with remeshed faces and projects the
    direction into each face's tangent plane.
    """
    guide = st.guide
    inv = obj.matrix_world.inverted()
    diag = mesh_diagonal(obj.data)
    spacing = st.sample_spacing if st.sample_spacing > 0 else diag / 100.0

    ev = None
    if st.project_to_surface:
        dg = context.evaluated_depsgraph_get()
        ev = obj.evaluated_get(dg)

    rows = []
    for wpts, wts in iter_guide_polylines(guide):
        if len(wpts) < 2:
            continue
        # Convert the Grease Pencil stroke into the same object-local space as
        # the exported OBJ, then resample it at a consistent spacing.
        lpts = [inv @ p for p in wpts]
        samples = resample(lpts, wts, spacing)
        if len(samples) < 2:
            continue

        if st.project_to_surface:
            # Legacy behavior: snap each sample to the evaluated surface.
            placed = []
            for pos, w in samples:
                ok, loc, nor, _idx = ev.closest_point_on_mesh(pos)
                if ok:
                    placed.append((loc, nor, w))

            for i, (pos, nor, w) in enumerate(placed):
                a = placed[max(i - 1, 0)][0]
                b = placed[min(i + 1, len(placed) - 1)][0]
                direction = b - a
                direction -= nor * direction.dot(nor)
                if direction.length < 1e-12:
                    continue
                direction.normalize()
                strength = st.strength * (w if st.strength_from_pressure else 1.0)
                if strength <= 0:
                    continue
                rows.append("%.9g %.9g %.9g %.9g %.9g %.9g %.6g" %
                            (*pos, *direction, strength))
        else:
            # No Blender-side projection: retain the original drawn positions.
            # The QuadWild patch performs the surface association after remesh.
            for i, (pos, w) in enumerate(samples):
                a = samples[max(i - 1, 0)][0]
                b = samples[min(i + 1, len(samples) - 1)][0]
                direction = b - a
                if direction.length < 1e-12:
                    continue
                direction.normalize()
                strength = st.strength * (w if st.strength_from_pressure else 1.0)
                if strength <= 0:
                    continue
                rows.append("%.9g %.9g %.9g %.9g %.9g %.9g %.6g" %
                            (*pos, *direction, strength))

    with open(path, "w") as f:
        f.write("\n".join(rows) + ("\n" if rows else ""))
    return len(rows)


def write_config(path, st):
    with open(path, "w") as f:
        f.write("do_remesh %d\n" % (1 if st.do_remesh else 0))
        f.write("sharp_feature_thr %g\n" % st.sharp_angle)
        f.write("alpha %g\n" % st.alpha)
        f.write("scaleFact %g\n" % st.scale_fact)
        # optional trailing lines added by the hints patch
        f.write("hint_gain %g\n" % st.hint_gain)
        f.write("hint_radius %g\n" % st.hint_radius)


def import_obj(filepath):
    before = set(bpy.data.objects)
    if hasattr(bpy.ops.wm, "obj_import"):
        bpy.ops.wm.obj_import(filepath=filepath)
    else:
        bpy.ops.import_scene.obj(filepath=filepath)
    new = [o for o in bpy.data.objects if o not in before]
    return new[0] if new else None


# ----------------------------------------------------------------------------
# Operators
# ----------------------------------------------------------------------------
class QW_OT_add_guide(bpy.types.Operator):
    bl_idname = "quadwild.add_guide"
    bl_label = "Create Guide Object"
    bl_description = "Add a grease pencil object for drawing 3D direction hints"

    @classmethod
    def poll(cls, context):
        return context.object and context.object.type == 'MESH'

    def execute(self, context):
        src = context.object
        try:
            bpy.ops.object.grease_pencil_add(type='EMPTY')
        except Exception as e:
            self.report({'ERROR'}, "Could not add grease pencil: %s" % e)
            return {'CANCELLED'}
        gp = context.object
        gp.name = src.name + "_guide"
        gp.matrix_world = src.matrix_world.copy()
        src.quadwild.guide = gp
        self.report({'INFO'}, "Draw guide strokes; the Project hints to surface option controls Blender-side snapping.")
        return {'FINISHED'}


class QW_OT_run(bpy.types.Operator):
    bl_idname = "quadwild.run"
    bl_label = "Run QuadWild"
    bl_description = "Export, run quadwild in the background and import the quad mesh"

    _timer = None
    _proc = None
    _tmp = None
    _src = None
    _name = ""
    _logf = None
    _logpath = ""

    @classmethod
    def poll(cls, context):
        return context.object and context.object.type == 'MESH' and QW_OT_run._proc is None

    def invoke(self, context, event):
        obj = context.object
        st = obj.quadwild
        exe = resolve_exe()
        if not exe:
            self.report({'ERROR'}, "quadwild executable not found. Set it in the add-on preferences.")
            return {'CANCELLED'}
        wd = bpy.path.abspath(prefs().working_dir) or os.path.dirname(os.path.abspath(exe))
        tmp = tempfile.mkdtemp(prefix="quadwild_")
        base = "mesh"
        mesh_path = os.path.join(tmp, base + ".obj")
        cfg_path = os.path.join(tmp, "setup.txt")
        args = [exe, mesh_path, st.stop_step, cfg_path]

        sharp_path = os.path.join(tmp, base + ".sharp") if st.use_marked_sharp else None
        n_sharp = export_mesh(context, obj, mesh_path, sharp_path)
        if sharp_path and n_sharp:
            args.append(sharp_path)

        write_config(cfg_path, st)

        if st.use_guide and st.guide:
            hp = os.path.join(tmp, base + ".hints")
            n = write_hints(context, obj, st, hp)
            if n == 0:
                self.report({'WARNING'}, "Guide has no usable samples; running without hints.")
            else:
                args.append(hp)
                self.report({'INFO'}, "%d hint samples written" % n)

        self._logpath = os.path.join(tmp, "quadwild.log")
        self._logf = open(self._logpath, "w")
        try:
            QW_OT_run._proc = subprocess.Popen(args, cwd=wd, stdout=self._logf,
                                               stderr=subprocess.STDOUT)
        except OSError as e:
            self._logf.close()
            self.report({'ERROR'}, "Failed to start quadwild: %s" % e)
            return {'CANCELLED'}
        self._tmp, self._src, self._base = tmp, obj.name, base
        self._timer = context.window_manager.event_timer_add(0.5, window=context.window)
        context.window_manager.modal_handler_add(self)
        self.report({'INFO'}, "QuadWild running... (ESC to cancel)")
        return {'RUNNING_MODAL'}

    def _cleanup(self, context):
        if self._timer:
            context.window_manager.event_timer_remove(self._timer)
        if self._logf:
            self._logf.close()
        QW_OT_run._proc = None

    def _show_log(self):
        try:
            with open(self._logpath) as f:
                txt = f.read()
        except OSError:
            txt = ""
        t = bpy.data.texts.get("quadwild.log") or bpy.data.texts.new("quadwild.log")
        t.clear()
        t.write(txt)

    def modal(self, context, event):
        if event.type == 'ESC':
            self._proc.kill()
            self._cleanup(context)
            self._show_log()
            self.report({'WARNING'}, "QuadWild cancelled")
            return {'CANCELLED'}
        if event.type != 'TIMER':
            return {'PASS_THROUGH'}
        rc = self._proc.poll()
        if rc is None:
            return {'PASS_THROUGH'}

        self._cleanup(context)
        self._show_log()
        src = bpy.data.objects.get(self._src)
        outs = glob.glob(os.path.join(self._tmp, self._base + "*quadrangulation*.obj"))
        if rc != 0 or not outs or src is None:
            self.report({'ERROR'}, "QuadWild failed (exit %s). See Text 'quadwild.log'." % rc)
            return {'CANCELLED'}
        smooth = [p for p in outs if "smooth" in os.path.basename(p)]
        out = (smooth or sorted(outs))[0]

        # replace previous result
        for o in list(bpy.data.objects):
            if o.get(MARK) == src.name:
                bpy.data.objects.remove(o, do_unlink=True)
        res = import_obj(out)
        if res is None:
            self.report({'ERROR'}, "Import failed")
            return {'CANCELLED'}
        res.name = src.name + src.quadwild.result_name
        res.matrix_world = src.matrix_world.copy()
        res[MARK] = src.name
        # make sure it lives in the active collection
        for c in list(res.users_collection):
            c.objects.unlink(res)
        context.collection.objects.link(res)
        if not prefs().keep_files:
            shutil.rmtree(self._tmp, ignore_errors=True)
        self.report({'INFO'}, "QuadWild done: %s (%d faces)" % (res.name, len(res.data.polygons)))
        return {'FINISHED'}


class QW_OT_open_temp(bpy.types.Operator):
    bl_idname = "quadwild.show_log"
    bl_label = "Show Log"

    def execute(self, context):
        t = bpy.data.texts.get("quadwild.log")
        if not t:
            self.report({'INFO'}, "No log yet")
            return {'CANCELLED'}
        for area in context.screen.areas:
            if area.type == 'TEXT_EDITOR':
                area.spaces.active.text = t
                return {'FINISHED'}
        self.report({'INFO'}, "Open a Text Editor and pick 'quadwild.log'")
        return {'FINISHED'}


# ----------------------------------------------------------------------------
# UI
# ----------------------------------------------------------------------------
class QW_PT_panel(bpy.types.Panel):
    bl_label = "QuadWild"
    bl_idname = "OBJECT_PT_quadwild"
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = "object"

    @classmethod
    def poll(cls, context):
        return context.object and context.object.type == 'MESH'

    def draw(self, context):
        st = context.object.quadwild
        lay = self.layout
        if not resolve_exe():
            lay.alert = True
            lay.label(text="Executable not set (Add-on Preferences)", icon='ERROR')
            lay.alert = False
        col = lay.column(align=True)
        col.prop(st, "stop_step")
        col.prop(st, "do_remesh")
        col.prop(st, "sharp_angle")
        col.prop(st, "alpha")
        col.prop(st, "scale_fact")
        col.prop(st, "use_marked_sharp")
        col.prop(st, "result_name")

        box = lay.box()
        box.label(text="Soft hints (grease pencil)")
        box.prop(st, "use_guide")
        row = box.row(align=True)
        row.prop(st, "guide", text="")
        row.operator("quadwild.add_guide", text="", icon='ADD')
        sub = box.column(align=True)
        sub.active = st.use_guide
        sub.prop(st, "project_to_surface")
        sub.prop(st, "hint_gain")
        sub.prop(st, "hint_radius")
        sub.prop(st, "strength")
        sub.prop(st, "strength_from_pressure")
        sub.prop(st, "sample_spacing")

        row = lay.row(align=True)
        row.scale_y = 1.5
        row.operator("quadwild.run", icon='MOD_REMESH')
        row.operator("quadwild.show_log", text="", icon='TEXT')


classes = (QWPrefs, QWSettings, QW_OT_add_guide, QW_OT_run, QW_OT_open_temp, QW_PT_panel)


def register():
    for c in classes:
        bpy.utils.register_class(c)
    bpy.types.Object.quadwild = PointerProperty(type=QWSettings)


def unregister():
    del bpy.types.Object.quadwild
    for c in reversed(classes):
        bpy.utils.unregister_class(c)


if __name__ == "__main__":
    register()
