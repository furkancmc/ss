"""Parameterised, bounded, read-only views of the local Neo4j graph."""
import os
from functools import lru_cache

from dotenv import dotenv_values
from neo4j import GraphDatabase, Query, READ_ACCESS
from neo4j.exceptions import DriverError, Neo4jError

from .thesis_data import ROOT


@lru_cache(maxsize=1)
def driver():
    env = {**dotenv_values(ROOT / ".env"), **os.environ}
    return GraphDatabase.driver(env.get("NEO4J_URI", "bolt://localhost:7687"),
                                auth=(env.get("NEO4J_USER", "neo4j"), env.get("NEO4J_PASSWORD", "")),
                                connection_timeout=3, connection_acquisition_timeout=4)


def rows(session, statement, **params):
    return session.run(Query(statement, timeout=5), params).data()


NEIGHBORS = """
MATCH (a:Entity {id:$id})-[r]-(b:Entity)
WHERE $edge = '' OR type(r) = $edge
RETURN startNode(r).id AS source, endNode(r).id AS target, type(r) AS kind,
       b.id AS id, coalesce(b.name,b.id) AS name
ORDER BY kind, id LIMIT $cap
"""
GROUPS = {
    "history": ["AMENDED_BY", "ADDED_BY", "ANNULLED_BY", "REPEALED_BY", "RATIFIED_BY", "HAS_FOOTNOTE"],
    "citations": ["HAS_CITATION", "TARGETS", "REFERS_TO", "EXCEPTS", "DELEGATES_TO", "DEFINES_BY",
                  "SANCTIONS_BY", "TRANSITIONAL_FOR", "IMPLEMENTS"],
    "entities": ["ASSIGNS", "DEFINES", "MENTIONS", "SUCCEEDED_BY"],
}


def graph(params):
    try:
        with driver().session(default_access_mode=READ_ACCESS) as session:
            return view(session, params)
    except (DriverError, Neo4jError, OSError):
        return {"error": "Neo4j’e bağlanılamadı. Tekrar deneyin."}


def view(session, params):
    node_id = params.get("id", "")
    if not node_id:
        return {"norms": rows(session, """
            MATCH (n:Norm) WHERE coalesce(n.is_stub,false)=false
            RETURN n.id AS id, coalesce(n.ad,n.name,n.id) AS name ORDER BY id LIMIT 500""")}
    record = rows(session, """
        MATCH (n:Entity {id:$id})
        RETURN n.id AS id,n.name AS name,n.baslik AS title,n.durum AS status,
               [l IN labels(n) WHERE l <> 'Entity'] AS labels,
               coalesce(n.metin,n.raw_text,n.context_sentence,n.tanim,n.ad) AS text
        LIMIT 1""", id=node_id)
    if not record:
        return {"item": None}
    node = record[0]
    ancestors = []
    current = node_id
    for _ in range(8):
        parent = rows(session, """
            MATCH (n:Entity {id:$id})<-[:CONTAINS]-(p:Entity)
            RETURN p.id AS id,p.name AS name ORDER BY id LIMIT 1""", id=current)
        if not parent:
            break
        ancestors.append(parent[0])
        current = parent[0]["id"]
    offset = max(0, int(params.get("offset", 0)))
    children = rows(session, """
        MATCH (n:Entity {id:$id})-[:CONTAINS]->(c:Entity)
        RETURN c.id AS id,c.name AS name,c.baslik AS title
        ORDER BY toIntegerOrNull(c.no),c.no,id SKIP $offset LIMIT 26""", id=node_id, offset=offset)
    groups = {}
    for key, kinds in GROUPS.items():
        groups[key] = rows(session, """
            MATCH (n:Entity {id:$id})-[r]-(b:Entity) WHERE type(r) IN $kinds
            RETURN type(r) AS kind,b.id AS id,b.name AS name,b.tarih AS date,
                   coalesce(b.raw_text,b.raw_match) AS excerpt
            ORDER BY date DESC,id LIMIT 30""", id=node_id, kinds=kinds)
    types = rows(session, "CALL db.relationshipTypes() YIELD relationshipType RETURN relationshipType ORDER BY relationshipType LIMIT 100")
    edge = params.get("edge", "")
    first = rows(session, NEIGHBORS, id=node_id, edge=edge, cap=12)
    links = list(first)
    if params.get("depth") == "2":
        for neighbor in dict.fromkeys(r["id"] for r in first):
            links.extend(rows(session, NEIGHBORS, id=neighbor, edge=edge, cap=4))
    return {"item": node, "ancestors": ancestors[::-1], "children": children[:25],
            "more": len(children)>25, "groups": groups, "links": links,
            "types": [t["relationshipType"] for t in types]}
