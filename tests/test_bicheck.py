"""Small, self-contained tests: no LDraw library, no Studio tables, no network."""
import os
from collections import Counter
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bicheck import compare, ldraw, lxfml, report  # noqa: E402
from bicheck.mapping import Mapping  # noqa: E402

I = "1,0,0,0,1,0,0,0,1"


def brick(uuid, design, material, x, y, z):
    return (f'<Brick uuid="{uuid}" designID="{design};A"><Part uuid="p{uuid}" designID="{design};A" '
            f'partType="rigid" materials="{material}:0"><Bone transformation="{I},{x},{y},{z}"/></Part></Brick>')


def lxfml_text(bricks, steps_xml):
    return (f'<LXFML><Bricks>{"".join(bricks)}</Bricks><Bags><NumberedBag name="Bag 1">'
            + "".join(f'<Brick brickRef="{b.split(chr(34))[1]}"/>' for b in bricks)
            + f'</NumberedBag></Bags><BuildingInstructions><BuildingInstruction name="BI" uuid="bi1"><Steps>'
            f'{steps_xml}</Steps></BuildingInstruction></BuildingInstructions></LXFML>')


# 12 plates in a row (0.8 LDD = one stud = 20 LDU), a sub-build of 2 first
BRICKS = [brick(f"b{i}", "3023", "194" if i % 3 else "199", 0.8 * i, 0, 0) for i in range(12)]
STEPS = ('<Step><SubBuild name="s"><Step><In brickRef="b0"/></Step><Step><In brickRef="b1"/></Step></SubBuild></Step>'
         + "".join(f'<Step><In brickRef="b{i}"/><In brickRef="b{i + 1}"/></Step>' for i in range(2, 12, 2)))


def mapping():
    m = Mapping()
    m.colors = {"194": 71, "199": 72}
    m.color_names = {71: "Light_Bluish_Grey", 72: "Dark_Bluish_Grey", 4: "Red"}
    m.finish()
    return m


def test_steps_subbuild_first():
    bi = lxfml.read(lxfml_text(BRICKS, STEPS))
    # sub-build steps 1, 2, then the step that adds the sub-build, then 5 steps of two
    assert [s.path for s in bi.steps[1:4]] == ["1.1", "1.2", "1"]
    by = {p.brick: p.step for p in bi.parts}
    assert by["b0"] == 1 and by["b1"] == 2 and by["b2"] == 4 and by["b11"] == 8
    assert all(p.bag == "Bag 1" for p in bi.parts)


def model_text(colours, shift=(0, 0, 0), turn=False):
    """The same 12 plates in LDraw: LDD x -> LDraw x, in a submodel placed by the main model."""
    lines = ["0 FILE main.ldr", "0 Main"]
    M = "0 0 1 0 1 0 -1 0 0" if turn else "1 0 0 0 1 0 0 0 1"
    lines.append(f"1 16 {shift[0]} {shift[1]} {shift[2]} {M} row.ldr")
    lines += ["0 STEP", "0 FILE row.ldr", "0 Row"]
    for i, c in enumerate(colours):
        lines.append(f"1 {c} {20 * i} 0 0 1 0 0 0 1 0 0 0 1 3023.dat")
        if i % 4 == 3:
            lines.append("0 STEP")
    return "\n".join(lines)


def read_model(tmp_path, text):
    p = tmp_path / "m.mpd"
    p.write_text(text, encoding="utf-8")
    return ldraw.read(str(p))


def test_model_reader(tmp_path):
    md = read_model(tmp_path, model_text([71] * 12, shift=(5, 0, 0)))
    assert len(md.parts) == 12
    assert md.parts[0].submodel == "row.ldr" and md.parts[0].step == 1 and md.parts[4].step == 2
    assert np.allclose(md.parts[1].p, [25, 0, 0])
    assert md.parts[0].global_step == 1


def colours_ok():
    return [72 if i % 3 == 0 else 71 for i in range(12)]


def test_finds_wrong_colour_in_any_frame(tmp_path):
    bi = lxfml.read(lxfml_text(BRICKS, STEPS))
    cols = colours_ok()
    cols[7] = 72  # should be 71: step of b7 is 6 (steps 4..8 add b2..b11 two at a time)
    md = read_model(tmp_path, model_text(cols, shift=(300, -40, 120), turn=True))
    r = compare.compare(bi, md, mapping())
    wrong = [x for x in r.issues if x.kind == "colour"]
    assert len(wrong) == 1
    assert wrong[0].step == 6
    placed = r.model.parts[r.model_items[wrong[0].model].index]
    assert (placed.submodel, placed.step, placed.line) == ("row.ldr", 2, 15)  # the 8th plate
    assert placed.global_step == 2
    assert not [x for x in r.issues if x.kind in ("missing", "extra")]
    d = report.data(r)
    assert "WRONG COLOUR: wants 3023 Light Bluish Grey (71), model has 3023 Dark Bluish Grey (72)" in report.text(d)
    assert "step    6" in report.find(d, "3023", "dark bluish")


def test_missing_and_extra(tmp_path):
    bi = lxfml.read(lxfml_text(BRICKS, STEPS))
    md = read_model(tmp_path, model_text(colours_ok()[:11] + [4]))  # last one red: no such part there? same family
    r = compare.compare(bi, md, mapping())
    kinds = sorted(x.kind for x in r.issues)
    assert kinds == ["colour"]
    md = read_model(tmp_path, model_text(colours_ok()[:10]))  # two left out
    r = compare.compare(bi, md, mapping())
    assert sorted(x.kind for x in r.issues) == ["missing", "missing"]
    assert sorted(x.step for x in r.issues) == [8, 8]


# -- the booklets (PDF) way: steps and counts ----------------------------------------------
EL = {71: "4211398", 72: "4211063"}   # 3023 in Light / Dark Bluish Grey (Rebrickable's element table)


def booklets(colours):
    """A booklet that adds the 12 plates four at a time, with its parts list."""
    from bicheck import booklet
    steps = []
    for n in range(3):
        c = Counter(EL[x] for x in colours[4 * n:4 * n + 4])
        steps.append(booklet.Step(0, 10 + n, n + 1, 1, [(e, q, 0.0) for e, q in c.items()]))
    return booklet.Booklets(["b.pdf"], steps, dict(Counter(EL[x] for x in colours)))


def booklet_check(tmp_path, model_colours):
    from bicheck import stepmatch
    m = mapping()
    md = read_model(tmp_path, model_text(model_colours))
    bi, unknown = stepmatch.make_bi(booklets(colours_ok()), md, m, "test")
    assert not unknown
    return stepmatch.match(bi, md, m)


def test_booklets_match():
    from bicheck.elements import Elements
    E = Elements(mapping())
    assert E.get("4211398") == ("3023", 71) and E.get("4211063") == ("3023", 72)


def test_booklets_wrong_colour(tmp_path):
    cols = colours_ok()
    cols[5] = 72   # should be 71; the second step of the booklet
    r = booklet_check(tmp_path, cols)
    assert [x.kind for x in r.issues] == ["colour"]
    x = r.issues[0]
    assert r.bi.steps[x.step].label == "2"
    assert r.model.parts[r.model_items[x.model].index].line == 14   # the 6th plate
    d = report.data(r)
    assert d["steps"][x.step]["label"] == "2"


def test_booklets_missing(tmp_path):
    r = booklet_check(tmp_path, colours_ok()[:10])
    assert sorted(x.kind for x in r.issues) == ["missing", "missing"]
    assert {r.bi.steps[x.step].label for x in r.issues} == {"3"}
    assert not booklet_check(tmp_path, colours_ok()).issues


def test_single_booklet_says_the_page(tmp_path):
    cols = colours_ok()
    cols[5] = 72
    r = booklet_check(tmp_path, cols)
    assert report.data(r)["steps"][r.issues[0].step]["book"] == "Page 11"


def test_lxfml_step_names_no_single_book(tmp_path):
    bi = lxfml.read(lxfml_text(BRICKS, STEPS))
    r = compare.compare(bi, read_model(tmp_path, model_text(colours_ok())), mapping())
    assert {s["book"] for s in report.data(r)["steps"].values()} == {""}


def test_colours_whose_names_mislead():
    from bicheck.elements import Elements
    m = mapping()
    m.color_names.update({89: "Blue_Violet", 431: "Bright_Blue_Violet", 112: "Medium_Violet",
                          213: "Medium_Blue_Violet", 73: "Medium_Blue"})
    m.color_rgb.update({89: "#1c58a7", 431: "#665ea7", 112: "#4861ac", 213: "#476fb6", 73: "#7396c8"})
    E = Elements(m)
    assert E.get("6614067") == ("3565", 431)   # Blue Violet, set 11505
    assert (E.color(89), E.color(112)) == (89, 112)


def near_minifig(tmp_path, desc):
    """Whether a plate missing in step 3 counts as a figure's, with a part of that name in step 2."""
    from bicheck import booklet, stepmatch
    m = mapping()
    m.lib.description = lambda file, hops=0: desc if file.startswith("3022") else "Plate  1 x  2"
    b = booklets(colours_ok())
    b.steps[1].parts.append(("302221", 1, 0.0))   # 3022 in red
    b.inventory["302221"] = 1
    text = model_text(colours_ok()[:11]) + "\n1 4 0 -8 0 1 0 0 0 1 0 0 0 1 3022.dat"
    bi, unknown = stepmatch.make_bi(b, read_model(tmp_path, text), m, "test")
    assert not unknown
    r = stepmatch.match(bi, read_model(tmp_path, text), m)
    return [x.fig for x in r.issues if x.kind == "missing" and r.bi_items[x.bi].family == "3023"]


def test_figure_needs_a_body_nearby(tmp_path):
    assert near_minifig(tmp_path, "Minifig Torso") == [True]
    assert near_minifig(tmp_path, "Minifig Ice Cream Scoop") == [False]


def pdf(path, word, steps, elements=(), first=1):
    """A booklet: a page per step (its number, "2x" labels under pictures), then the parts list."""
    import pytest
    fz = pytest.importorskip("pymupdf")
    from PIL import Image
    import io
    buf = io.BytesIO()
    Image.new("RGB", (20, 20), (200, 30, 30)).save(buf, "PNG")
    doc = fz.open()
    for n, qtys in enumerate(steps, start=first):
        pg = doc.new_page()
        pg.insert_text((50, 40), word, fontsize=10)
        for i, q in enumerate(qtys):
            pg.insert_image(fz.Rect(50 + 60 * i, 100, 70 + 60 * i, 120), stream=buf.getvalue())
            pg.insert_text((50 + 60 * i, 130), f"{q}x", fontsize=8)
        pg.insert_text((50, 170), str(n), fontsize=26)
    if elements:
        pg = doc.new_page()
        for i, (e, q) in enumerate(elements):
            pg.insert_image(fz.Rect(50 + 60 * i, 100, 70 + 60 * i, 120), stream=buf.getvalue())
            pg.insert_text((50 + 60 * i, 130), f"{q}x", fontsize=8)
            pg.insert_text((50 + 60 * i, 140), e, fontsize=6)
    doc.save(str(path))
    return str(path)


def test_booklet_in_two_languages_read_once(tmp_path, monkeypatch):
    from bicheck import booklet, getbooklets
    monkeypatch.setattr(getbooklets, "home", lambda: str(tmp_path / "home"))
    steps = [(1 + n % 3, 1 + n % 4) for n in range(20)]
    els = [(str(4211390 + i), 2 + i) for i in range(6)]
    en = pdf(tmp_path / "en.pdf", "Mushrooms", steps, els)
    fr = pdf(tmp_path / "fr.pdf", "Champignons", steps + [(1,)], els)   # with a page more
    one = booklet.read([en])
    assert len(one.steps) == 20 and one.inventory == dict(els)
    for _ in range(2):   # read, then from the cache
        b = booklet.load([en, fr])
        assert (b.files, b.copies) == ([en], [fr])
        assert b.inventory == one.inventory and len(b.steps) == 20


def other_pdfs(folder):
    """PDFs that aren't instructions: a text, a list of parts, and a booklet locked with a password."""
    import pytest
    fz = pytest.importorskip("pymupdf")
    doc = fz.open()
    for n in range(12):   # big page numbers, but no "2x"
        pg = doc.new_page()
        pg.insert_text((50, 100), "A review of set 11505, with 2x the fun", fontsize=11)
        pg.insert_text((50, 700), str(n + 1), fontsize=20)
    doc.save(str(folder / "review.pdf"))
    doc = fz.open()
    pg = doc.new_page()
    for i in range(20):   # counted parts, but no steps
        pg.insert_text((50, 40 + 20 * i), "2x", fontsize=8)
        pg.insert_text((90, 40 + 20 * i), str(4211390 + i), fontsize=8)
    doc.save(str(folder / "inventory.pdf"))
    doc = fz.open(pdf(folder / "tmp.pdf", "x", [(1, 2)] * 20))
    doc.save(str(folder / "locked.pdf"), encryption=fz.PDF_ENCRYPT_AES_256, user_pw="test", owner_pw="test")
    doc.close()
    (folder / "tmp.pdf").unlink()
    return [str(folder / f"{n}.pdf") for n in ("inventory", "locked", "review")]


def test_other_pdfs_left_out(tmp_path, monkeypatch):
    from bicheck import booklet, getbooklets
    monkeypatch.setattr(getbooklets, "home", lambda: str(tmp_path / "home"))
    folder = tmp_path / "11505"
    folder.mkdir()
    others = other_pdfs(folder)
    els = [(str(4211390 + i), 2 + i) for i in range(6)]
    book = pdf(folder / "6614067.pdf", "x", [(1, 2)] * 20, els)
    # a booklet that only starts after many pages of text, and one with no parts list
    late = pdf(folder / "late.pdf", "x", [()] * 40 + [(3, 1)] * 20, first=21)
    for _ in range(2):   # read, then from the cache
        b = booklet.load(others + [book, late])
        assert (b.files, b.others, b.copies) == ([book, late], others, [])
        assert b.inventory == dict(els) and len(b.steps) == 80
    assert booklet.find(str(folder / "model.ldr"), "11505") == [book, late]
    b = booklet.read([others[0], others[2]])   # no booklet at all: nothing is left out
    assert len(b.files) == 2 and not b.others


def test_given_folder_leaves_out_other_pdfs(tmp_path, monkeypatch, capsys):
    from bicheck import cli, getbooklets
    monkeypatch.setattr(getbooklets, "home", lambda: str(tmp_path / "home"))
    folder = tmp_path / "pdfs"
    folder.mkdir()
    other_pdfs(folder)
    pdf(folder / "6614067.pdf", "x", [(1, 2)] * 20, [(str(4211390 + i), 2) for i in range(6)])
    model = tmp_path / "model.ldr"
    model.write_text(model_text(colours_ok()), encoding="utf-8")
    assert cli.main([str(model), "11505", str(folder), "--no-report"]) == 0
    out = capsys.readouterr().out
    assert "Compared with the booklets 6614067.pdf by" in out
    assert "Left out, not LEGO instructions: inventory.pdf, locked.pdf, review.pdf." in out


def parts_list(path, extra):
    """A booklet with a step and a parts list of six ordinary parts, then what extra(page, png) draws."""
    import pytest
    fz = pytest.importorskip("pymupdf")
    from PIL import Image
    import io

    def png(w, h):
        buf = io.BytesIO()
        Image.new("RGB", (int(w), int(h)), (150, 140, 115)).save(buf, "PNG")
        return buf.getvalue()
    doc = fz.open()
    doc.new_page().insert_text((50, 170), "1", fontsize=26)
    pg = doc.new_page(width=550, height=500)
    for i in range(6):
        x = 40 + 60 * i
        pg.insert_image(fz.Rect(x, 100, x + 20, 120), stream=png(20 + i, 20))
        pg.insert_text((x, 130), "2x", fontsize=6)
        pg.insert_text((x, 137), str(4211390 + i), fontsize=6)
    extra(fz, pg, png)
    doc.save(str(path))
    return str(path)


def test_parts_list_big_or_no_picture(tmp_path):
    from bicheck import booklet

    def plate(fz, pg, png):   # set 42693's 16 x 16 plate: a picture 168 points wide
        pg.insert_image(fz.Rect(34, 300, 202, 398), stream=png(168, 98))
        pg.insert_text((34, 407), "1x", fontsize=6)
        pg.insert_text((34, 414), "4613196", fontsize=6)
        pg.insert_text((400, 407), "3x", fontsize=6)   # and a part with no picture at all
        pg.insert_text((400, 414), "302221", fontsize=6)
    inv = booklet.read([parts_list(tmp_path / "a.pdf", plate)]).inventory
    assert inv["4613196"] == 1 and inv["302221"] == 3 and sum(inv.values()) == 16


def test_element_number_in_two_pieces(tmp_path):
    from bicheck import booklet

    def flower(fz, pg, png):   # as in set 42693: "65508" and "818", the middle 8 drawn twice
        pg.insert_image(fz.Rect(400, 300, 410, 310), stream=png(10, 10))
        pg.insert_text((400, 319), "1x", fontsize=6)
        pg.insert_text((400, 326), "65508", fontsize=6)
        pg.insert_text((400 + fz.get_text_length("6550", fontsize=6), 326), "818", fontsize=6)
    inv = booklet.read([parts_list(tmp_path / "a.pdf", flower)]).inventory
    assert inv["6550818"] == 1 and len(inv) == 7

    at = lambda t, x: (t, 6.0, (x, 0, x + 3.5 * len(t), 7), "f")
    names = lambda *spans: [t for t, r in booklet._elements(spans)]
    assert names(at("6550", 0), at("818", 14)) == ["6550818"]           # end to end
    assert names(at("65508", 0), at("918", 14)) == []                   # not the same digit
    assert names(at("6550818", 0), at("6225073", 26)) == ["6550818", "6225073"]   # neighbours


def test_different_booklets_all_read(tmp_path):
    from bicheck import booklet
    els = [(str(4211390 + i), 2 + i) for i in range(6)]
    a = [(1 + n % 3, 1 + n % 4) for n in range(20)]
    b = [(1 + n % 4, 2 + n % 5, 1) for n in range(20)]
    # numbered on, numbered again from 1, and with the whole parts list in both
    for k, (first, ea) in enumerate([(21, ()), (1, ()), (1, els)]):
        p = [pdf(tmp_path / f"{k}a.pdf", "x", a, ea), pdf(tmp_path / f"{k}b.pdf", "x", b, els, first)]
        got = booklet.read(p)
        assert not got.copies and len(got.steps) == 40


def test_booklet_links():
    from bicheck import getbooklets as g
    pasted = ('"https://www.lego.com/cdn/product-assets/product.bi.core.pdf/6672240.pdf" '
              'https://www.lego.com/cdn/product-assets/product.bi.core.pdf/6672242.pdf, https://example.com/x.html')
    assert [u.rsplit("/", 1)[1] for u in g.links_in(pasted)] == ["6672240.pdf", "6672242.pdf"]
    cdn = "https://www.lego.com/cdn/product-assets/product.bi.core.pdf/"
    items = [{"URL": cdn + "1.pdf", "description": "BI 3004/72 - 21373 V29 1/2"},
             {"URL": cdn + "2.pdf", "description": "BI 3004/72 - 21373 V29 2/2"},
             {"URL": cdn + "3.pdf", "description": "BI 3004/72 - 21373 V39 1/2"},
             {"URL": "https://evil.example/4.pdf", "description": "V39 2/2"}]
    assert g.pick(items) == [cdn + "1.pdf", cdn + "2.pdf"]   # one printing; only lego.com links


def test_detect_sets(tmp_path):
    from bicheck import detect
    # sets are read from the two folders above a model too, and pytest's own ("pytest-1174") can name one
    tmp_path = tmp_path / "models" / "mine"
    tmp_path.mkdir(parents=True)
    assert detect.sets()["21373"] == "Downton Abbey"
    named = set(detect._named().values())
    assert "Downton Abbey" in named and "Fire Station" not in named   # a name many sets share
    cases = {"21373 - Downton Abbey.ldr": "21373", "850_fork_lift_truck.ldr": "850", "852-1.mpd": "852"}
    for name, sku in cases.items():
        p = tmp_path / name
        p.write_text("0 model\n1 4 0 0 0 1 0 0 0 1 0 0 0 1 3001.dat\n", encoding="utf-8")
        assert detect.guess(str(p))[0].sku == sku
    p = tmp_path / "castle.ldr"
    p.write_text("0 My castle\n0 Name: castle.ldr\n1 4 0 0 0 1 0 0 0 1 0 0 0 1 3001.dat\n", encoding="utf-8")
    assert detect.guess(str(p)) == []
