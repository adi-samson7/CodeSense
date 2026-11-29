from app.parsers import parse_file
from app.parsers.python_parser import parse_python


def _sym(ex, qn):
    return next(s for s in ex.symbols if s.qualified_name == qn)


def test_python_structures():
    src = '''"""Module doc."""
import os
from .db import Session as S
from app.models import User

API_URL = os.getenv("API_URL")

class Base:
    pass

class Service(Base):
    """Does work."""
    class Config:
        strict = True

    def __init__(self, repo: "UserRepo"):
        self.repo = repo

    @property
    def name(self) -> str:
        return "x"

    async def run(self, n: int = 3) -> list[int]:
        helper(n)
        self.repo.save(User(name="a"))
        return [os.environ["HOME"]]

def helper(x):
    return x

@app.get("/items/{item_id}")
def read_item(item_id: int):
    return session.query(User).filter_by(id=item_id).first()
'''
    ex = parse_python(src, "app/service.py")
    assert ex.module_doc == "Module doc."
    assert {i.module for i in ex.imports} == {"os", "db", "app.models"}
    rel = next(i for i in ex.imports if i.module == "db")
    assert rel.level == 1 and rel.names == [("Session", "S")]
    svc = _sym(ex, "Service")
    assert svc.kind == "class" and svc.docstring == "Does work." and svc.meta["bases"] == ["Base"]
    assert _sym(ex, "Service.Config").parent == "Service"  # nested class
    run = _sym(ex, "Service.run")
    assert run.kind == "method" and run.meta["is_async"] and run.meta["returns"] == "list[int]"
    assert run.meta["params"][1] == {"name": "n", "type": "int", "default": "3"}
    assert _sym(ex, "Service.name").meta["is_property"]
    assert svc.meta["attr_types"] == {"repo": "UserRepo"}
    ep = _sym(ex, "read_item")
    assert ep.kind == "endpoint" and ep.meta["route"] == "/items/{item_id}" and ep.meta["http_methods"] == ["GET"]
    assert any(a["op"] == "read" and "User" in a["models"] for a in ep.meta["db_access"])
    assert {("Service.run", "helper"), ("Service.run", "self.repo.save")} <= {(c.caller, c.callee) for c in ex.calls}
    assert {"API_URL", "HOME"} <= {v for v, _ in ex.env_vars}
    assert _sym(ex, "API_URL").kind == "config"


def test_python_tests_detected():
    ex = parse_python("def test_a():\n    assert f()\n\nclass TestX:\n    def test_b(self):\n        pass\n", "tests/test_mod.py")
    assert _sym(ex, "test_a").kind == "test"
    assert _sym(ex, "TestX.test_b").kind == "test"


def test_malformed_python_does_not_crash():
    ex = parse_file("def broken(:\n  pass", "bad.py", "python")
    assert ex.errors and not ex.symbols


def test_variable_values_never_stored():
    ex = parse_python('SECRET_KEY = "super-secret-value"\n', "settings.py")
    assert "super-secret" not in (ex.symbols[0].signature or "")


def test_typescript_extraction():
    src = '''import { a as b, c } from "./util";
import React from "react";
export interface Shape { area(): number }
export class Circle extends Base implements Shape {
  constructor(private r: number) { super(); }
  area(): number { return helper(this.r); }
}
export const handler = async (req) => { await fetch("/api/items/" + req.id); return b(1); };
const key = process.env.API_KEY;
'''
    ex = parse_file(src, "src/shapes.ts", "typescript")
    names = {s.qualified_name: s for s in ex.symbols}
    assert names["Shape"].kind == "interface"
    assert names["Circle"].kind == "class" and names["Circle.area"].kind == "method"
    assert names["handler"].kind == "function"
    assert {(i.module, tuple(i.names)) for i in ex.imports} >= {("./util", (("a", "b"), ("c", "c"))), ("react", (("default", "React"),))}
    assert ("Circle", "Base", "EXTENDS") in {(i.child, i.base, i.relation) for i in ex.inherits}
    assert ("Circle", "Shape", "IMPLEMENTS") in {(i.child, i.base, i.relation) for i in ex.inherits}
    assert ("Circle.area", "helper") in {(c.caller, c.callee) for c in ex.calls}
    assert ("API_KEY", 9) in ex.env_vars
    assert {"Shape", "Circle", "handler"} <= set(ex.exports)


def test_express_routes_detected():
    src = 'const app = express();\napp.post("/login", loginHandler);\nfunction loginHandler(req, res) { res.send(1) }\n'
    ex = parse_file(src, "server.js", "javascript")
    ep = next(s for s in ex.symbols if s.kind == "endpoint")
    assert ep.meta["route"] == "/login" and ep.meta["http_methods"] == ["POST"] and ep.meta["handler"] == "loginHandler"


def test_java_extraction():
    src = '''package x;
import java.util.List;
@Entity
public class User extends BaseEntity implements Serializable {
  @GetMapping("/users")
  public List<User> all() { return repo.findAll(); }
}'''
    ex = parse_file(src, "src/User.java", "java")
    user = next(s for s in ex.symbols if s.name == "User")
    assert user.kind == "db_model"
    all_ = next(s for s in ex.symbols if s.name == "all")
    assert all_.kind == "endpoint" and all_.meta["route"] == "/users"
    assert ("User", "BaseEntity", "EXTENDS") in {(i.child, i.base, i.relation) for i in ex.inherits}
    assert ex.imports[0].module == "java.util" and ex.imports[0].names == [("List", "List")]


def test_go_rust_c_extraction():
    go = parse_file('package m\nimport "fmt"\ntype S struct{}\nfunc (s *S) Run() { fmt.Println(1); helper() }\nfunc helper() {}\n', "m.go", "go")
    assert {s.qualified_name for s in go.symbols} >= {"S", "S.Run", "helper"}
    rs = parse_file("use crate::db::{Pool, Conn};\nstruct A;\nimpl A { fn new() -> Self { A } }\nfn main() { A::new(); }\n", "src/main.rs", "rust")
    assert {s.qualified_name for s in rs.symbols} >= {"A", "A.new", "main"}
    assert rs.imports[0].module == "crate.db" and ("Pool", "Pool") in rs.imports[0].names
    c = parse_file('#include "util.h"\nint add(int a, int b) { return helper(a) + b; }\n', "add.c", "c")
    assert c.symbols[0].name == "add" and c.imports[0].module == "util.h"


def test_partial_parse_of_malformed_js():
    ex = parse_file("function ok() { return 1 }\nfunction bad( {", "x.js", "javascript")
    assert ex.partial and any(s.name == "ok" for s in ex.symbols)


def test_data_parsers():
    j = parse_file('{"name": "web", "dependencies": {"react": "^18"}, "scripts": {"dev": "vite"}}', "package.json", "json")
    assert j.symbols[0].kind == "module" and j.imports[0].module == "react"
    sql = parse_file("CREATE TABLE users (id int);\nSELECT * FROM users JOIN orders ON 1=1;", "s.sql", "sql")
    assert sql.symbols[0].kind == "table" and ("orders", "read", 2) in sql.tables
    md = parse_file("# Title\ntext\n## Setup\nrun it", "README.md", "markdown")
    assert [s.name for s in md.symbols] == ["Title", "Setup"]
    y = parse_file("services:\n  db:\n    image: x\nversion: 3\n", "c.yml", "yaml")
    assert {s.name for s in y.symbols} == {"services", "version"}
    bad = parse_file("{not json", "x.json", "json")
    assert bad.errors


def test_unsupported_language():
    ex = parse_file("anything", "Dockerfile", "dockerfile")
    assert ex.errors and ex.symbols == []
