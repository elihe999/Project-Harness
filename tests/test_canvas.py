#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""画布纯函数的单元测试：解析 / 序列化、文档变换、文件名、图遍历与 XMind。"""
import io
import json
import unittest
import zipfile

from project_harness import canvas
from project_harness.canvas import (
    CanvasCorruptError,
    CanvasCycleError,
    CanvasError,
    CanvasLimitError,
)

NOW = "2026-12-28 10:00:00"


def raw_doc(nodes, edges=(), view=None):
    return {"version": 1, "nodes": list(nodes), "edges": list(edges),
            "view": view if view is not None else canvas.default_view()}


def raw_node(node_id, kind="sticky", ref_id="", text="", color="default", x=0.0, y=0.0):
    return {"id": node_id, "kind": kind, "ref_id": ref_id, "text": text, "color": color,
            "x": x, "y": y, "created_at": NOW, "updated_at": NOW}


def raw_edge(edge_id, from_id, to_id):
    return {"id": edge_id, "from_id": from_id, "to_id": to_id, "created_at": NOW}


def sample_doc():
    doc = canvas.empty_doc()
    doc = canvas.add_node(doc, "item", ref_id="item-1", x=120, y=-40, node_id="n_item", now=NOW)
    doc = canvas.add_node(doc, "sticky", text="先定方案", color="yellow", node_id="n_sticky", now=NOW)
    doc = canvas.add_edge(doc, "n_item", "n_sticky", edge_id="e_1", now=NOW)
    return doc


class ParseTests(unittest.TestCase):
    def test_dump_parse_roundtrip(self):
        doc = sample_doc()
        again = canvas.parse_doc(canvas.dump_doc(doc))
        self.assertEqual(again, doc)
        self.assertNotIn("name", again)  # 文件里不存画布名（tasks D1）
        self.assertTrue(canvas.dump_doc(doc).endswith("\n"))

    def test_invalid_json(self):
        with self.assertRaises(CanvasCorruptError):
            canvas.parse_doc("{not json")
        with self.assertRaises(CanvasCorruptError):
            canvas.parse_doc(b"\xff\xfe")

    def test_top_level_must_be_object(self):
        for text in ("[]", "1", '"x"', "null"):
            with self.assertRaises(CanvasCorruptError):
                canvas.parse_doc(text)

    def test_version_rules(self):
        with self.assertRaises(CanvasCorruptError):
            canvas.parse_doc('{"nodes": [], "edges": []}')
        for bad in ('"1"', "true", "0", "-1", "1.5"):
            with self.assertRaises(CanvasCorruptError):
                canvas.parse_doc('{"version": %s, "nodes": [], "edges": []}' % bad)
        with self.assertRaises(CanvasCorruptError) as ctx:
            canvas.parse_doc('{"version": 2, "nodes": [], "edges": []}')
        self.assertEqual(ctx.exception.reason, "版本过新")

    def test_nodes_must_be_list(self):
        with self.assertRaises(CanvasCorruptError):
            canvas.parse_doc('{"version": 1, "edges": []}')
        with self.assertRaises(CanvasCorruptError):
            canvas.parse_doc('{"version": 1, "nodes": {}, "edges": []}')

    def test_node_checks(self):
        cases = [
            ("kind", raw_node("n1", kind="note")),
            ("dup", raw_node("n1")),
            ("x", raw_node("n2", x="10")),
            ("ref", raw_node("n3", kind="item", ref_id="")),
            ("sticky_ref", raw_node("n4", kind="sticky", ref_id="x")),
            ("color", raw_node("n5", color="purple")),
            ("id", {"kind": "sticky", "x": 0, "y": 0}),
        ]
        for label, node in cases:
            nodes = [node]
            if label == "dup":
                nodes = [raw_node("n1"), raw_node("n1")]
            with self.subTest(label=label):
                with self.assertRaises(CanvasCorruptError):
                    canvas.parse_doc(json.dumps(raw_doc(nodes), ensure_ascii=False))

    def test_nan_coordinates_are_corrupt(self):
        text = '{"version": 1, "nodes": [{"id": "n1", "kind": "sticky", "x": NaN, "y": 0}], "edges": []}'
        with self.assertRaises(CanvasCorruptError):
            canvas.parse_doc(text)

    def test_edge_checks(self):
        nodes = [raw_node("a"), raw_node("b"), raw_node("c")]
        cases = {
            "dangling": [raw_edge("e1", "a", "zzz")],
            "self": [raw_edge("e1", "a", "a")],
            "duplicate": [raw_edge("e1", "a", "b"), raw_edge("e2", "a", "b")],
            "cycle": [raw_edge("e1", "a", "b"), raw_edge("e2", "b", "c"), raw_edge("e3", "c", "a")],
            "duplicate_id": [raw_edge("e1", "a", "b"), raw_edge("e1", "b", "c")],
        }
        for label, edges in cases.items():
            with self.subTest(label=label):
                with self.assertRaises(CanvasCorruptError):
                    canvas.parse_doc(json.dumps(raw_doc(nodes, edges), ensure_ascii=False))

    def test_unknown_keys_ignored_and_timestamps_normalized(self):
        node = {"id": "n1", "kind": "sticky", "x": 0, "y": 0, "extra": "x", "created_at": 123}
        doc = {"version": 1, "nodes": [node], "edges": [], "other": {"a": 1}}
        parsed = canvas.parse_doc(json.dumps(doc))
        self.assertEqual(parsed["nodes"][0]["created_at"], "")
        self.assertEqual(parsed["nodes"][0]["updated_at"], "")
        self.assertEqual(parsed["nodes"][0]["color"], "default")
        self.assertNotIn("extra", parsed["nodes"][0])
        self.assertNotIn("other", parsed)

    def test_view_falls_back_to_default(self):
        for view in (None, {}, {"zoom": 5, "pan_x": 0, "pan_y": 0}, {"zoom": "1"}, [1, 2, 3]):
            with self.subTest(view=view):
                doc = {"version": 1, "nodes": [], "edges": []}
                if view is not None:
                    doc["view"] = view
                parsed = canvas.parse_doc(json.dumps(doc))
                self.assertEqual(parsed["view"], canvas.default_view())

    def test_edge_label_is_kept_and_defaults_empty(self):
        nodes = [raw_node("a"), raw_node("b")]
        edge = raw_edge("e1", "a", "b")
        parsed = canvas.parse_doc(json.dumps(raw_doc(nodes, [edge])))
        self.assertEqual(parsed["edges"][0]["label"], "")
        edge["label"] = "先做这个"
        parsed = canvas.parse_doc(json.dumps(raw_doc(nodes, [edge])))
        self.assertEqual(parsed["edges"][0]["label"], "先做这个")
        edge["label"] = 123  # 非字符串按空串处理，不判损坏
        parsed = canvas.parse_doc(json.dumps(raw_doc(nodes, [edge])))
        self.assertEqual(parsed["edges"][0]["label"], "")

    def test_view_kept_when_valid(self):
        doc = {"version": 1, "nodes": [], "edges": [],
               "view": {"zoom": 0.5, "pan_x": -12, "pan_y": 34}}
        parsed = canvas.parse_doc(json.dumps(doc))
        self.assertEqual(parsed["view"], {"zoom": 0.5, "pan_x": -12.0, "pan_y": 34.0})


class TransformTests(unittest.TestCase):
    def test_add_node_validations(self):
        doc = canvas.empty_doc()
        with self.assertRaises(CanvasError) as ctx:
            canvas.add_node(doc, "note")
        self.assertEqual(ctx.exception.field, "kind")
        with self.assertRaises(CanvasError) as ctx:
            canvas.add_node(doc, "item", ref_id="")
        self.assertEqual(ctx.exception.field, "ref_id")
        with self.assertRaises(CanvasError) as ctx:
            canvas.add_node(doc, "sticky", text="x" * 501)
        self.assertEqual(ctx.exception.field, "text")
        with self.assertRaises(CanvasError) as ctx:
            canvas.add_node(doc, "sticky", color="purple")
        self.assertEqual(ctx.exception.field, "color")
        with self.assertRaises(CanvasError) as ctx:
            canvas.add_node(doc, "sticky", x=float("nan"))
        self.assertEqual(ctx.exception.field, "x")
        node = canvas.add_node(doc, "sticky", node_id="n1", now=NOW)["nodes"][0]
        self.assertEqual(node["id"], "n1")
        self.assertEqual(node["created_at"], NOW)
        self.assertTrue(canvas.add_node(doc, "sticky")["nodes"][0]["id"].startswith("n_"))

    def test_node_limit(self):
        doc = raw_doc([raw_node("n%d" % i) for i in range(canvas.MAX_NODES)])
        self.assertEqual(len(doc["nodes"]), canvas.MAX_NODES)
        with self.assertRaises(CanvasLimitError):
            canvas.add_node(doc, "sticky")

    def test_edge_rules(self):
        doc = sample_doc()  # n_item -> n_sticky
        with self.assertRaises(CanvasError) as ctx:
            canvas.validate_new_edge(doc, "n_item", "n_item")
        self.assertEqual(ctx.exception.field, "to_id")
        with self.assertRaises(CanvasError) as ctx:
            canvas.validate_new_edge(doc, "n_item", "n_sticky")
        self.assertEqual(ctx.exception.field, "to_id")
        with self.assertRaises(CanvasError):
            canvas.validate_new_edge(doc, "n_item", "missing")
        # 反向会成环（A->B 之后 B->A），由环检测而不是重复检测拒绝
        with self.assertRaises(CanvasCycleError):
            canvas.validate_new_edge(doc, "n_sticky", "n_item")

    def test_cycle_and_diamond(self):
        doc = canvas.empty_doc()
        for node_id in ("a", "b", "c", "d"):
            doc = canvas.add_node(doc, "sticky", node_id=node_id, now=NOW)
        doc = canvas.add_edge(doc, "a", "b", edge_id="e1", now=NOW)
        doc = canvas.add_edge(doc, "b", "c", edge_id="e2", now=NOW)
        with self.assertRaises(CanvasCycleError):
            canvas.add_edge(doc, "c", "a", edge_id="e3")
        self.assertTrue(canvas.would_cycle(doc, "c", "a"))
        self.assertFalse(canvas.would_cycle(doc, "a", "c"))
        # 菱形允许：a->b、a->c、b->d、c->d
        diamond = canvas.add_edge(doc, "a", "c", edge_id="e4", now=NOW)
        diamond = canvas.add_edge(diamond, "a", "d", edge_id="e5", now=NOW)
        diamond = canvas.add_edge(diamond, "b", "d", edge_id="e6", now=NOW)
        diamond = canvas.add_edge(diamond, "c", "d", edge_id="e7", now=NOW)
        self.assertEqual(len(diamond["edges"]), 6)  # a->b、b->c 两条 + 菱形四条

    def test_edge_limit(self):
        nodes = [raw_node("n%d" % i) for i in range(canvas.MAX_EDGES + 3)]
        edges = [raw_edge("e%d" % i, "n%d" % i, "n%d" % (i + 1)) for i in range(canvas.MAX_EDGES)]
        doc = raw_doc(nodes, edges)
        with self.assertRaises(CanvasLimitError):
            canvas.validate_new_edge(doc, "n400", "n401")

    def test_remove_node_cascades_and_keeps_others(self):
        doc = sample_doc()
        doc = canvas.add_node(doc, "sticky", node_id="n_other", now=NOW)
        result, removed = canvas.remove_node(doc, "n_item")
        self.assertEqual(removed, ["e_1"])
        self.assertEqual([n["id"] for n in result["nodes"]], ["n_sticky", "n_other"])
        self.assertEqual(result["edges"], [])
        with self.assertRaises(CanvasError) as ctx:
            canvas.remove_node(doc, "missing")
        self.assertEqual(ctx.exception.kind, "not_found")

    def test_update_node(self):
        doc = sample_doc()
        with self.assertRaises(CanvasError) as ctx:
            canvas.update_node(doc, "n_item", {"text": "x"})
        self.assertEqual(ctx.exception.field, "text")
        with self.assertRaises(CanvasError) as ctx:
            canvas.update_node(doc, "n_item", {"kind": "sticky"})
        self.assertEqual(ctx.exception.field, "kind")
        with self.assertRaises(CanvasError) as ctx:
            canvas.update_node(doc, "n_item", {"x": "left"})
        self.assertEqual(ctx.exception.field, "x")
        # 值没变时 updated_at 不动
        same = canvas.update_node(doc, "n_item", {"x": doc["nodes"][0]["x"]}, now="2027-01-01 00:00:00")
        self.assertEqual(same["nodes"][0]["updated_at"], NOW)
        moved = canvas.update_node(doc, "n_item", {"x": 5, "y": 6}, now="2027-01-01 00:00:00")
        self.assertEqual((moved["nodes"][0]["x"], moved["nodes"][0]["y"]), (5.0, 6.0))
        self.assertEqual(moved["nodes"][0]["updated_at"], "2027-01-01 00:00:00")
        recolored = canvas.update_node(doc, "n_sticky", {"color": "pink", "text": "改"}, now=NOW)
        self.assertEqual(recolored["nodes"][1]["color"], "pink")
        self.assertEqual(recolored["nodes"][1]["text"], "改")

    def test_set_edge_label(self):
        doc = sample_doc()  # e_1: n_item -> n_sticky
        labelled = canvas.set_edge_label(doc, "e_1", "  先做这个  ")
        self.assertEqual(labelled["edges"][0]["label"], "先做这个")
        cleared = canvas.set_edge_label(labelled, "e_1", "")
        self.assertEqual(cleared["edges"][0]["label"], "")
        with self.assertRaises(CanvasError) as ctx:
            canvas.set_edge_label(doc, "e_1", "x" * 31)
        self.assertEqual(ctx.exception.field, "label")
        with self.assertRaises(CanvasError) as ctx:
            canvas.set_edge_label(doc, "missing", "x")
        self.assertEqual(ctx.exception.kind, "not_found")
        self.assertEqual(doc["edges"][0]["label"], "")

    def test_set_view(self):
        doc = sample_doc()
        moved = canvas.set_view(doc, 0.5, -10, 20)
        self.assertEqual(moved["view"], {"zoom": 0.5, "pan_x": -10.0, "pan_y": 20.0})
        for zoom in (0.1, 2.5, "1", float("nan")):
            with self.subTest(zoom=zoom):
                with self.assertRaises(CanvasError) as ctx:
                    canvas.set_view(doc, zoom, 0, 0)
                self.assertEqual(ctx.exception.field, "zoom")
        self.assertEqual(doc["view"], canvas.default_view())

    def test_transforms_do_not_mutate_input(self):
        doc = sample_doc()
        before = json.loads(json.dumps(doc))
        canvas.add_node(doc, "sticky", now=NOW)
        canvas.update_node(doc, "n_sticky", {"text": "new"}, now=NOW)
        canvas.remove_node(doc, "n_item")
        canvas.add_edge(canvas.add_node(doc, "sticky", node_id="n_x", now=NOW), "n_x", "n_sticky")
        canvas.remove_edge(doc, "e_1")
        canvas.set_view(doc, 2, 1, 1)
        self.assertEqual(doc, before)


class FilenameTests(unittest.TestCase):
    def test_sanitize(self):
        self.assertEqual(canvas.safe_canvas_filename("方案 梳理"), "方案_梳理")
        self.assertEqual(canvas.safe_canvas_filename("a/b:c*d"), "a_b_c_d")
        self.assertEqual(canvas.safe_canvas_filename(".."), "canvas")
        self.assertEqual(canvas.safe_canvas_filename("***"), "canvas")
        self.assertEqual(canvas.safe_canvas_filename(".leading."), "leading")
        self.assertEqual(len(canvas.safe_canvas_filename("x" * 200)), 80)

    def test_reserved_device_names(self):
        for name, expected in (("con", "_con"), ("COM1", "_COM1"), ("Lpt9", "_Lpt9"), ("nul.txt", "_nul.txt")):
            with self.subTest(name=name):
                self.assertEqual(canvas.safe_canvas_filename(name), expected)
        # 非保留名不加前缀
        self.assertEqual(canvas.safe_canvas_filename("console"), "console")
        self.assertEqual(canvas.sanitize_filename("con", "prompt"), "con")


class TreeTests(unittest.TestCase):
    def test_walk_tree_and_skipped(self):
        doc = canvas.empty_doc()
        for node_id in ("a", "b", "c", "d", "isolated"):
            doc = canvas.add_node(doc, "sticky", node_id=node_id, now=NOW)
        doc = canvas.add_edge(doc, "a", "b", edge_id="e1", now=NOW)
        doc = canvas.add_edge(doc, "a", "c", edge_id="e2", now=NOW)
        doc = canvas.add_edge(doc, "b", "d", edge_id="e3", now=NOW)
        doc = canvas.add_edge(doc, "c", "d", edge_id="e4", now=NOW)
        tree = canvas.walk_tree(doc, "a")
        self.assertEqual(tree["order"], ["a", "b", "c", "d"])
        self.assertEqual(tree["parent"]["d"], "b")
        self.assertEqual(tree["skipped"], 1)  # isolated
        with self.assertRaises(CanvasError) as ctx:
            canvas.walk_tree(doc, "missing")
        self.assertEqual(ctx.exception.field, "root_id")


class XMindTests(unittest.TestCase):
    def build(self):
        doc = canvas.empty_doc()
        for node_id in ("a", "b", "c", "d"):
            doc = canvas.add_node(doc, "sticky", node_id=node_id, now=NOW)
        doc = canvas.add_edge(doc, "a", "b", edge_id="e1", now=NOW)
        doc = canvas.add_edge(doc, "a", "c", edge_id="e2", now=NOW)
        doc = canvas.add_edge(doc, "b", "d", edge_id="e3", now=NOW)
        doc = canvas.add_edge(doc, "c", "d", edge_id="e4", now=NOW)
        summaries = {"a": "根 🎯", "b": "左", "c": "右", "d": "共享子节点"}
        return canvas.build_xmind(doc, "a", summaries, "方案梳理")

    def test_zip_layout(self):
        data = self.build()
        self.assertTrue(data.startswith(b"PK"))
        archive = zipfile.ZipFile(io.BytesIO(data))
        names = archive.namelist()
        self.assertEqual(names, ["mimetype", "content.json", "metadata.json", "manifest.json",
                                 "Thumbnails/thumbnail.png"])
        self.assertEqual(archive.getinfo("mimetype").compress_type, zipfile.ZIP_STORED)
        self.assertEqual(archive.read("mimetype"), b"application/vnd.xmind.workbook")

    def test_content_tree(self):
        archive = zipfile.ZipFile(io.BytesIO(self.build()))
        content = json.loads(archive.read("content.json"))
        sheet = content[0]
        self.assertEqual(sheet["class"], "sheet")
        self.assertEqual(sheet["title"], "方案梳理")
        root = sheet["rootTopic"]
        self.assertEqual(root["title"], "根 🎯")
        self.assertEqual(root["class"], "topic")
        self.assertEqual(root["structureClass"], "org.xmind.ui.map.unbalanced")
        children = {child["title"] for child in root["children"]["attached"]}
        self.assertEqual(children, {"左", "右"})
        leaves = {}
        for child in root["children"]["attached"]:
            leaves[child["title"]] = [leaf["title"] for leaf in child.get("children", {}).get("attached", [])]
        # 菱形下 D 只挂在最先发现它的父节点（BFS：左）下
        self.assertEqual(leaves, {"左": ["共享子节点"], "右": []})

    def test_edge_label_goes_to_child_notes(self):
        doc = canvas.empty_doc()
        doc = canvas.add_node(doc, "sticky", node_id="a", now=NOW)
        doc = canvas.add_node(doc, "sticky", node_id="b", now=NOW)
        doc = canvas.add_edge(doc, "a", "b", edge_id="e1", now=NOW)
        doc = canvas.set_edge_label(doc, "e1", "先做这个")
        archive = zipfile.ZipFile(io.BytesIO(canvas.build_xmind(doc, "a", {"a": "根", "b": "子"})))
        content = json.loads(archive.read("content.json"))
        child = content[0]["rootTopic"]["children"]["attached"][0]
        self.assertEqual(child["notes"]["plain"]["content"], "先做这个")
        # 没有标签的连线不带 notes，避免给所有子主题平白加字段
        plain = canvas.build_xmind(canvas.remove_edge(doc, "e1"), "a", {"a": "根"})
        content = json.loads(zipfile.ZipFile(io.BytesIO(plain)).read("content.json"))
        self.assertNotIn("notes", content[0]["rootTopic"])

    def test_metadata_and_manifest(self):
        archive = zipfile.ZipFile(io.BytesIO(self.build()))
        metadata = json.loads(archive.read("metadata.json"))
        content = json.loads(archive.read("content.json"))
        self.assertEqual(metadata["activeSheetId"], content[0]["id"])
        self.assertEqual(metadata["dataStructureVersion"], "3")
        self.assertEqual(metadata["creator"]["name"], "project-harness")
        manifest = json.loads(archive.read("manifest.json"))
        self.assertEqual(set(manifest["file-entries"]),
                         {"content.json", "metadata.json", "Thumbnails/thumbnail.png"})
        self.assertEqual(archive.read("Thumbnails/thumbnail.png")[:8], b"\x89PNG\r\n\x1a\n")


class AutodrawTests(unittest.TestCase):
    """自动画图：只补缺的节点、按类型分列、关系画成带标签的连线。"""

    def test_fills_missing_nodes_by_type(self):
        doc = canvas.empty_doc()
        items = [{"id": "r1", "type": "requirement"}, {"id": "r2", "type": "requirement"},
                 {"id": "b1", "type": "bug"}]
        result = canvas.plan_autodraw(doc, items, [], now=NOW)
        self.assertEqual(result["added_nodes"], 3)
        nodes = result["doc"]["nodes"]
        self.assertEqual([node["ref_id"] for node in nodes], ["r1", "r2", "b1"])
        # 同类型竖着排一列，换类型换下一列
        self.assertEqual(nodes[0]["x"], nodes[1]["x"])
        self.assertLess(nodes[0]["y"], nodes[1]["y"])
        self.assertGreater(nodes[2]["x"], nodes[0]["x"])
        self.assertEqual(nodes[2]["y"], nodes[0]["y"])
        self.assertTrue(all(node["kind"] == "item" for node in nodes))

    def test_keeps_existing_nodes_and_edges(self):
        doc = canvas.empty_doc()
        doc = canvas.add_node(doc, "item", ref_id="r1", x=900, y=20, node_id="n_r1", now=NOW)
        doc = canvas.add_node(doc, "sticky", text="先定方案", x=0, y=0, node_id="n_s", now=NOW)
        doc = canvas.add_edge(doc, "n_s", "n_r1", edge_id="e_keep", now=NOW)
        items = [{"id": "r1", "type": "requirement"}, {"id": "b1", "type": "bug"}]
        result = canvas.plan_autodraw(doc, items, [], now=NOW)
        self.assertEqual(result["added_nodes"], 1)
        kept = [node for node in result["doc"]["nodes"] if node.get("id") == "n_r1"][0]
        self.assertEqual((kept["x"], kept["y"]), (900.0, 20.0))
        # 新节点排在已有内容右侧，不跟 r1 叠在一起
        added = [node for node in result["doc"]["nodes"] if node["ref_id"] == "b1"][0]
        self.assertGreater(added["x"], 900)
        self.assertEqual([edge["id"] for edge in result["doc"]["edges"]], ["e_keep"])

    def test_links_become_labelled_edges_once(self):
        doc = canvas.empty_doc()
        items = [{"id": "a", "type": "requirement"}, {"id": "b", "type": "requirement"}]
        links = [{"from_item_id": "a", "to_item_id": "b", "relation_label": "阻塞"},
                 {"from_item_id": "a", "to_item_id": "b", "relation_label": "关联"}]
        result = canvas.plan_autodraw(doc, items, links, now=NOW)
        self.assertEqual(result["added_edges"], 1)
        edge = result["doc"]["edges"][0]
        self.assertEqual(edge["label"], "阻塞")
        again = canvas.plan_autodraw(result["doc"], items, links, now=NOW)
        self.assertEqual((again["added_nodes"], again["added_edges"]), (0, 0))

    def test_cycle_links_are_skipped(self):
        doc = canvas.empty_doc()
        items = [{"id": "a", "type": "requirement"}, {"id": "b", "type": "requirement"}]
        links = [{"from_item_id": "a", "to_item_id": "b", "relation_label": "阻塞"},
                 {"from_item_id": "b", "to_item_id": "a", "relation_label": "阻塞"}]
        result = canvas.plan_autodraw(doc, items, links, now=NOW)
        self.assertEqual(result["added_edges"], 1)
        self.assertEqual(result["skipped_edges"], 1)
        self.assertEqual(len(result["doc"]["edges"]), 1)

    def test_cases_become_nodes_and_labelled_edges(self):
        doc = canvas.empty_doc()
        items = [{"id": "a", "type": "requirement"}]
        cases = [{"id": "tc1", "number": 1}, {"id": "tc2", "number": 2}]
        case_links = [{"item_id": "a", "case_id": "tc1"}]
        result = canvas.plan_autodraw(doc, items, [], now=NOW,
                                      cases=cases, case_links=case_links)
        self.assertEqual(result["added_nodes"], 3)
        nodes = result["doc"]["nodes"]
        self.assertEqual([node["kind"] for node in nodes], ["item", "case", "case"])
        # 用例单独起一列，排在工单列的右边，彼此竖着排
        item_node, first_case, second_case = nodes
        self.assertGreater(first_case["x"], item_node["x"])
        self.assertEqual(first_case["x"], second_case["x"])
        self.assertLess(first_case["y"], second_case["y"])
        edge = result["doc"]["edges"][0]
        self.assertEqual((edge["from_id"], edge["to_id"], edge["label"]),
                         (item_node["id"], first_case["id"], canvas.AUTODRAW_CASE_LABEL))
        again = canvas.plan_autodraw(result["doc"], items, [], now=NOW,
                                     cases=cases, case_links=case_links)
        self.assertEqual((again["added_nodes"], again["added_edges"]), (0, 0))

    def test_case_limit_counts_cases(self):
        doc = canvas.empty_doc()
        cases = [{"id": "tc%d" % index, "number": index} for index in range(canvas.MAX_NODES + 1)]
        with self.assertRaises(CanvasLimitError):
            canvas.plan_autodraw(doc, [], [], now=NOW, cases=cases, case_links=[])

    def test_node_limit_is_reported(self):
        doc = canvas.empty_doc()
        items = [{"id": "i%d" % index, "type": "bug"} for index in range(canvas.MAX_NODES + 1)]
        with self.assertRaises(CanvasLimitError):
            canvas.plan_autodraw(doc, items, [], now=NOW)


if __name__ == "__main__":
    unittest.main()

