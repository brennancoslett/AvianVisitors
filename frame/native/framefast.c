/*
 * framefast: C versions of the local renderer's hottest loops, for a Pi Zero W.
 *
 * Each function reproduces its Python counterpart in render_labels.py or
 * render_local.py operation for operation (same double arithmetic in the same
 * order, JavaScript-style rounding), so layouts come out identical; the tests
 * compare both. Grids and point lists arrive as buffers: a uint8 grid of
 * w*h cells (row-major), points as float64 x,y pairs, the packer's summed-area
 * table as int32. native.py builds this on first use and falls back to the
 * Python versions if it can't.
 */
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <float.h>
#include <math.h>
#include <stdlib.h>
#include <string.h>

static inline double jround(double x) { return floor(x + 0.5); }

/* math.hypot exactly as CPython computes it (Modules/mathmodule.c,
 * vector_norm for two values): exact scaling and squaring, fma-based error
 * terms and one correction step. libm's hypot() can differ from it in the
 * last bit, which is enough to change a label decision. */
typedef struct { double hi, lo; } DL;
static inline DL dl_fast_sum(double a, double b) { double x = a + b, z = x - a; DL r = {x, b - z}; return r; }
static inline DL dl_mul(double x, double y) { double z = x * y; DL r = {z, fma(x, y, -z)}; return r; }

static double py_hypot(double x, double y) {
    x = fabs(x);
    y = fabs(y);
    double mx = x > y ? x : y;
    if (isinf(mx)) return mx;
    if (isnan(x) || isnan(y)) return NAN;
    if (mx == 0.0) return mx;
    int max_e;
    frexp(mx, &max_e);
    if (max_e < -1023) return DBL_MIN * py_hypot(x / DBL_MIN, y / DBL_MIN);
    double scale = ldexp(1.0, -max_e), csum = 1.0, frac1 = 0.0, frac2 = 0.0, v[2] = {x, y};
    for (int i = 0; i < 2; i++) {
        double t = v[i] * scale;
        DL pr = dl_mul(t, t), sm = dl_fast_sum(csum, pr.hi);
        csum = sm.hi;
        frac1 += pr.lo;
        frac2 += sm.lo;
    }
    double h = sqrt(csum - 1.0 + (frac1 + frac2));
    DL pr = dl_mul(-h, h), sm = dl_fast_sum(csum, pr.hi);
    csum = sm.hi;
    frac1 += pr.lo;
    frac2 += sm.lo;
    double c = csum - 1.0 + (frac1 + frac2);
    h += c / (2.0 * h);
    return h / scale;
}
#define hypot py_hypot

typedef struct { const unsigned char *g; long w, h; } Grid;

static inline int at(const Grid *G, long x, long y) {
    if (x < 0 || y < 0 || x >= G->w || y >= G->h) return 0;
    return G->g[y * G->w + x] != 0;
}

static int get_grid(Py_buffer *b, long w, long h, Grid *G) {
    if (b->len < (Py_ssize_t)(w * h)) {
        PyErr_SetString(PyExc_ValueError, "grid buffer too small");
        return -1;
    }
    G->g = (const unsigned char *)b->buf;
    G->w = w;
    G->h = h;
    return 0;
}

/* band_ink(grid, gw, gh, pts, px, W, H, asc, desc, ink) -> float */
static PyObject *band_ink(PyObject *self, PyObject *args) {
    Py_buffer gb, pb;
    long gw, gh;
    double px, W, H, asc, desc, ink;
    if (!PyArg_ParseTuple(args, "y*lly*dddddd", &gb, &gw, &gh, &pb, &px, &W, &H, &asc, &desc, &ink))
        return NULL;
    Grid G;
    PyObject *ret = NULL;
    double *hits = NULL, *e = NULL;
    if (get_grid(&gb, gw, gh, &G) < 0) goto done;
    const double *P = (const double *)pb.buf;
    Py_ssize_t n = pb.len / (Py_ssize_t)(2 * sizeof(double));

    double res = (double)gw / W, res2 = (double)gh / H;
    if (res2 > res) res = res2;
    long rows = (long)ceil((asc + desc) * px * res) + 1;
    if (rows < 11) rows = 11;
    double step = 1.0 / (2 * res);
    if (step > 1) step = 1;
    e = malloc(sizeof(double) * rows);
    if (!e) { PyErr_NoMemory(); goto done; }
    for (long r = 0; r < rows; r++) e[r] = -desc + (asc + desc) * r / (rows - 1);

    Py_ssize_t cap = 256, nh = 0;
    hits = malloc(sizeof(double) * cap);
    if (!hits) { PyErr_NoMemory(); goto done; }
    for (Py_ssize_t i = 1; i < n; i++) {
        double ax = P[2 * (i - 1)], ay = P[2 * (i - 1) + 1];
        double dx = P[2 * i] - ax, dy = P[2 * i + 1] - ay;
        double d = hypot(dx, dy);
        if (d < 1e-6) continue;
        double ux = dx / d, uy = dy / d;
        long cnt = (long)jround(d / step);
        if (cnt < 1) cnt = 1;
        if (nh + cnt > cap) {
            while (nh + cnt > cap) cap *= 2;
            double *nhp = realloc(hits, sizeof(double) * cap);
            if (!nhp) { PyErr_NoMemory(); goto done; }
            hits = nhp;
        }
        for (long j = 0; j < cnt; j++) {
            double qx = ax + dx * (double)j / (double)cnt;
            double qy = ay + dy * (double)j / (double)cnt;
            long c = 0;
            for (long r = 0; r < rows; r++) {
                long X = (long)floor((qx + uy * e[r] * px) / W * (double)gw + 0.5);
                long Y = (long)floor((qy - ux * e[r] * px) / H * (double)gh + 0.5);
                c += at(&G, X, Y);
            }
            hits[nh++] = (double)c / (double)rows;
        }
    }
    if (nh == 0) { ret = PyFloat_FromDouble(1.0); goto done; }
    long win = (long)jround(px * 0.45 / step);
    if (win < 2) win = 2;
    if (nh <= win) {
        double s = 0.0;
        for (Py_ssize_t i = 0; i < nh; i++) s += hits[i];
        ret = PyFloat_FromDouble(s / (double)nh);
        goto done;
    }
    double s = 0.0, worst = 0.0;
    for (Py_ssize_t i = 0; i < nh; i++) {
        s += hits[i];
        if (i >= win) s -= hits[i - win];
        if (i >= win - 1 && s / win > worst) worst = s / win;
        if (worst > ink) break;
    }
    ret = PyFloat_FromDouble(worst);
done:
    free(hits);
    free(e);
    PyBuffer_Release(&gb);
    PyBuffer_Release(&pb);
    return ret;
}

/* hug_share(grid, gw, gh, pts, px, W, H, reach_em, near) -> float */
static PyObject *hug_share(PyObject *self, PyObject *args) {
    Py_buffer gb, pb;
    long gw, gh;
    double px, W, H, reach_em, nearc;
    if (!PyArg_ParseTuple(args, "y*lly*ddddd", &gb, &gw, &gh, &pb, &px, &W, &H, &reach_em, &nearc))
        return NULL;
    Grid G;
    PyObject *ret = NULL;
    if (get_grid(&gb, gw, gh, &G) < 0) goto done;
    const double *P = (const double *)pb.buf;
    Py_ssize_t n = pb.len / (Py_ssize_t)(2 * sizeof(double));
    double reach = px * reach_em + nearc;
    long nd = 0;
    double D[512];
    for (double d = 0; d <= reach && nd < 512; d += 2) D[nd++] = d;
    long nearn = 0, alln = 0;
    for (Py_ssize_t i = 1; i < n; i++) {
        double ax = P[2 * (i - 1)], ay = P[2 * (i - 1) + 1];
        double dx = P[2 * i] - ax, dy = P[2 * i + 1] - ay;
        double L = hypot(dx, dy);
        if (L < 1e-6) continue;
        double nx = -dy / L, ny = dx / L;
        long cnt = (long)jround(L);
        if (cnt < 1) cnt = 1;
        alln += cnt;
        for (long j = 0; j < cnt; j++) {
            double x = ax + dx * (double)j / (double)cnt;
            double y = ay + dy * (double)j / (double)cnt;
            for (long k = 0; k < nd; k++) {
                long X1 = (long)floor((x + nx * D[k]) / W * (double)gw + 0.5);
                long Y1 = (long)floor((y + ny * D[k]) / H * (double)gh + 0.5);
                long X2 = (long)floor((x - nx * D[k]) / W * (double)gw + 0.5);
                long Y2 = (long)floor((y - ny * D[k]) / H * (double)gh + 0.5);
                if (at(&G, X1, Y1) || at(&G, X2, Y2)) { nearn++; break; }
            }
        }
    }
    ret = PyFloat_FromDouble(alln ? (double)nearn / (double)alln : 0.0);
done:
    PyBuffer_Release(&gb);
    PyBuffer_Release(&pb);
    return ret;
}

/* ink_depth(grid, gw, gh, W, H, px, py, tx, ty, cap) -> float */
static PyObject *ink_depth(PyObject *self, PyObject *args) {
    Py_buffer gb;
    long gw, gh;
    double W, H, p0, p1, tx, ty, cap;
    if (!PyArg_ParseTuple(args, "y*llddddddd", &gb, &gw, &gh, &W, &H, &p0, &p1, &tx, &ty, &cap))
        return NULL;
    Grid G;
    PyObject *ret = NULL;
    if (get_grid(&gb, gw, gh, &G) < 0) goto done;
    double nx = ty, ny = -tx, out = 0;
    for (int si = 0; si < 2; si++) {
        double s = si == 0 ? 1 : -1;
        if (!at(&G, (long)jround((p0 + nx * s * 1.5) / W * (double)gw),
                (long)jround((p1 + ny * s * 1.5) / H * (double)gh)))
            continue;
        long miss = 0;
        double d = 1.5;
        while (d <= cap) {
            if (at(&G, (long)jround((p0 + nx * s * d) / W * (double)gw), (long)jround((p1 + ny * s * d) / H * (double)gh)))
                miss = 0;
            else if (++miss > 4)
                break;
            d += 0.5;
        }
        out = d - miss * 0.5;
        break;
    }
    ret = PyFloat_FromDouble(out);
done:
    PyBuffer_Release(&gb);
    return ret;
}

/* offset_probe(grid, gw, gh, run, W, H, px, win) -> (plus, minus, normals)
 * The probing loop of offset_run(): window normals and the ink counts on
 * each side. normals is a bytes object of float64 nx,ny pairs. */
static PyObject *offset_probe(PyObject *self, PyObject *args) {
    Py_buffer gb, rb;
    long gw, gh, win;
    double W, H, px;
    if (!PyArg_ParseTuple(args, "y*lly*dddl", &gb, &gw, &gh, &rb, &W, &H, &px, &win))
        return NULL;
    Grid G;
    PyObject *ret = NULL, *norms = NULL;
    if (get_grid(&gb, gw, gh, &G) < 0) goto done;
    const double *R = (const double *)rb.buf;
    Py_ssize_t n = rb.len / (Py_ssize_t)(2 * sizeof(double));
    norms = PyBytes_FromStringAndSize(NULL, (Py_ssize_t)(2 * n * sizeof(double)));
    if (!norms) goto done;
    double *N = (double *)PyBytes_AS_STRING(norms);
    long plus = 0, minus = 0;
    for (Py_ssize_t i = 0; i < n; i++) {
        Py_ssize_t ia = i - win < 0 ? 0 : i - win, ib = i + win > n - 1 ? n - 1 : i + win;
        double vx = -(R[2 * ib + 1] - R[2 * ia + 1]), vy = R[2 * ib] - R[2 * ia];
        double L = hypot(vx, vy);
        if (L == 0) L = 1;
        N[2 * i] = vx / L;
        N[2 * i + 1] = vy / L;
        for (int d = 1; d <= 3; d++) {
            double probe = d * px * 0.35;
            if (at(&G, (long)jround((R[2 * i] + vx / L * probe) / W * (double)gw),
                   (long)jround((R[2 * i + 1] + vy / L * probe) / H * (double)gh)))
                plus++;
            if (at(&G, (long)jround((R[2 * i] - vx / L * probe) / W * (double)gw),
                   (long)jround((R[2 * i + 1] - vy / L * probe) / H * (double)gh)))
                minus++;
        }
    }
    ret = Py_BuildValue("llO", plus, minus, norms);
done:
    Py_XDECREF(norms);
    PyBuffer_Release(&gb);
    PyBuffer_Release(&rb);
    return ret;
}

/* collides(sat, GW, GH, boxes, tx, ty, stride) -> bytes, one 0/1 per candidate.
 * boxes: float64 rows (ax, bx, ay, by, sx_or_0): for a mask run, the grid
 * range is trunc((t + a*s)/stride)..trunc((t + b*s)/stride); label sub-boxes
 * pass s = 0 and offsets in a/b directly (flag column 4 == 0). */
static PyObject *collides(PyObject *self, PyObject *args) {
    Py_buffer sb, bb, xb, yb;
    long GW, GH;
    double stride, sx, sy;
    int is_mask;
    if (!PyArg_ParseTuple(args, "y*lly*y*y*dddp", &sb, &GW, &GH, &bb, &xb, &yb, &stride, &sx, &sy, &is_mask))
        return NULL;
    PyObject *ret = NULL;
    const int *S = (const int *)sb.buf;
    long sw = GW + 1;
    if (sb.len < (Py_ssize_t)((GH + 1) * sw * sizeof(int))) {
        PyErr_SetString(PyExc_ValueError, "sat buffer too small");
        goto done;
    }
    const double *B = (const double *)bb.buf;
    Py_ssize_t nb = bb.len / (Py_ssize_t)(4 * sizeof(double));
    const double *TX = (const double *)xb.buf, *TY = (const double *)yb.buf;
    Py_ssize_t nc = xb.len / (Py_ssize_t)sizeof(double);
    ret = PyBytes_FromStringAndSize(NULL, nc);
    if (!ret) goto done;
    char *out = PyBytes_AS_STRING(ret);
    for (Py_ssize_t c = 0; c < nc; c++) {
        double tx = TX[c], ty = TY[c];
        char hit = 0;
        for (Py_ssize_t k = 0; k < nb && !hit; k++) {
            double x0, x1, y0, y1;
            if (is_mask) {      /* B = xa, xb, y, unused: Packer._ranges */
                x0 = trunc((tx + B[4 * k] * sx) / stride);
                x1 = trunc((tx + B[4 * k + 1] * sx) / stride);
                y0 = trunc((ty + B[4 * k + 2] * sy) / stride);
                y1 = trunc((ty + (B[4 * k + 2] + 1) * sy) / stride);
            } else {            /* B = dx0, dy0, dx1, dy1: Packer._label_ranges */
                x0 = trunc((tx + B[4 * k]) / stride);
                y0 = trunc((ty + B[4 * k + 1]) / stride);
                x1 = trunc((tx + B[4 * k + 2]) / stride);
                y1 = trunc((ty + B[4 * k + 3]) / stride);
            }
            long ix0 = x0 < 0 ? 0 : (long)x0, iy0 = y0 < 0 ? 0 : (long)y0;
            long ix1 = x1 > GW - 1 ? GW - 1 : (long)x1, iy1 = y1 > GH - 1 ? GH - 1 : (long)y1;
            if (ix1 < ix0 || iy1 < iy0) continue;
            long s = (long)S[(iy1 + 1) * sw + ix1 + 1] - S[iy0 * sw + ix1 + 1] - S[(iy1 + 1) * sw + ix0] + S[iy0 * sw + ix0];
            if (s > 0) hit = 1;
        }
        out[c] = hit;
    }
done:
    PyBuffer_Release(&sb);
    PyBuffer_Release(&bb);
    PyBuffer_Release(&xb);
    PyBuffer_Release(&yb);
    return ret;
}

static PyObject *hypot_py(PyObject *self, PyObject *args) {
    double x, y;
    if (!PyArg_ParseTuple(args, "dd", &x, &y)) return NULL;
    return PyFloat_FromDouble(py_hypot(x, y));
}

static PyMethodDef methods[] = {
    {"hypot", hypot_py, METH_VARARGS, "math.hypot, as computed here (for tests)"},
    {"band_ink", band_ink, METH_VARARGS, "render_labels.band_ink"},
    {"hug_share", hug_share, METH_VARARGS, "render_labels.hug_share"},
    {"ink_depth", ink_depth, METH_VARARGS, "render_labels.ink_depth"},
    {"offset_probe", offset_probe, METH_VARARGS, "render_labels.offset_run's probing loop"},
    {"collides", collides, METH_VARARGS, "render_local.Packer._hit over _ranges/_label_ranges"},
    {NULL, NULL, 0, NULL},
};

static struct PyModuleDef module = {PyModuleDef_HEAD_INIT, "framefast", NULL, -1, methods};

PyMODINIT_FUNC PyInit_framefast(void) { return PyModule_Create(&module); }
