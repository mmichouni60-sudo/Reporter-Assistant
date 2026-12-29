"""Administrator-only registry endpoints; no secrets leave the server."""
import ipaddress
import os
import sqlite3
from fastapi import APIRouter, Depends, HTTPException, Request, Query, Path
from typing import Literal
from app.source_catalog import CatalogStore, CatalogReadError
from app.source_relationships import RelationshipStore, ManualRelation, Decision
from app.source_semantics import SemanticStore, SemanticEdit
from app.source_metrics import MetricStore, MetricEdit, MetricDecision
from app.source_reports import SourcePreview, PreviewRequest, PreviewUnavailable
from app.access_control import require
from app.data_sources import (SourceInput, SourceConflict, SourceNotFound, SourceUnavailable, source_store)

router = APIRouter(prefix="/api/data-sources", dependencies=[Depends(require("sources"))])


def operation(fn):
    try:
        return fn(source_store())
    except SourceConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except SourceNotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except (CatalogReadError, PreviewUnavailable) as exc:
        raise HTTPException(503, str(exc)) from exc
    except (SourceUnavailable, OSError, sqlite3.Error) as exc:
        raise HTTPException(503, "ذخیره‌سازی منابع داده یا کلید رمزگذاری در دسترس نیست.") from exc


def local_tls_allowed(request):
    if os.getenv("REPORT_SOURCE_ALLOW_UNTRUSTED_TLS", "no").strip().lower() != "yes":
        return False
    try:
        return ipaddress.ip_address(request.client.host).is_loopback
    except (ValueError, AttributeError):
        return False


def validate_tls(spec, request):
    if spec.trust_server_certificate and not local_tls_allowed(request):
        raise HTTPException(422, "عدم اعتبارسنجی گواهی فقط برای آزمون و شناخت محلیِ صریح مجاز است.")


@router.get("")
def list_sources(request: Request):
    return operation(lambda store: {"sources": store.list(), "key_initialized": store.key_ready(),
        "allow_untrusted_tls": local_tls_allowed(request),
        "current": {"configured": all(os.getenv(k, "") for k in ("DB_SERVER","DB_NAME","DB_USER","DB_PASSWORD")),
                    "engine": "sqlserver", "server": os.getenv("DB_SERVER", ""), "database": os.getenv("DB_NAME", "")}})


@router.post("", status_code=201)
def create_source(spec: SourceInput, request: Request):
    validate_tls(spec, request)
    result = operation(lambda store: store.save(spec))
    request.state.audit_target = result["id"]
    return result


@router.put("/{source_id}")
def update_source(source_id: str, spec: SourceInput, request: Request):
    validate_tls(spec, request)
    return operation(lambda store: store.save(spec, source_id))


@router.post("/{source_id}/test")
def test_source(source_id: str, request: Request):
    result = operation(lambda store: store.test(source_id, allow_untrusted=local_tls_allowed(request)))
    if result["last_test_status"] != "connected":
        request.state.audit_outcome = "error"
    return result


@router.get("/{source_id}/catalog")
def list_catalog(source_id: str):
    return operation(lambda store: CatalogStore(store).list(source_id))


@router.post("/{source_id}/catalog/scan")
def scan_catalog(source_id: str, request: Request):
    return operation(lambda store: CatalogStore(store).scan(source_id,allow_untrusted=local_tls_allowed(request)))


@router.get("/{source_id}/catalog/{snapshot_id}/objects")
def catalog_objects(source_id: str, snapshot_id: str,
                    schema: str | None = Query(None,max_length=128),
                    kind: Literal["table","view"] | None = None,
                    query: str | None = Query(None,max_length=257),
                    offset: int = Query(0,ge=0,le=10000),
                    limit: int = Query(50,ge=1,le=100)):
    return operation(lambda store: CatalogStore(store).objects(source_id,snapshot_id,schema=schema,
                      kind=kind,query=query,offset=offset,limit=limit))


@router.get("/{source_id}/catalog/{snapshot_id}/objects/{object_no}")
def catalog_object(source_id: str,snapshot_id: str,object_no: int = Path(...,ge=1,le=10000)):
    return operation(lambda store: CatalogStore(store).detail(source_id,snapshot_id,object_no))

 
@router.get("/{source_id}/catalog/{snapshot_id}/relationships")
def list_relationships(source_id: str,snapshot_id: str,
                       origin: Literal["declared","suggested","manual"] | None = None,
                       decision: Literal["pending","approved","rejected"] | None = None,
                       query: str | None = Query(None,max_length=257),
                       offset: int = Query(0,ge=0,le=10000),limit: int = Query(50,ge=1,le=100)):
    return operation(lambda store: RelationshipStore(store).list(source_id,snapshot_id,origin=origin,
                      decision=decision,query=query,offset=offset,limit=limit))


@router.post("/{source_id}/catalog/{snapshot_id}/relationships/generate")
def generate_relationships(source_id: str,snapshot_id: str):
    return operation(lambda store: RelationshipStore(store).generate(source_id,snapshot_id))


@router.post("/{source_id}/catalog/{snapshot_id}/relationships/manual")
def manual_relationship(source_id: str,snapshot_id: str,spec: ManualRelation,request: Request):
    result=operation(lambda store: RelationshipStore(store).manual(source_id,snapshot_id,spec))
    request.state.audit_target=result["id"]
    return result


@router.post("/{source_id}/catalog/{snapshot_id}/relationships/{relation_id}/validate")
def validate_relationship(source_id: str,snapshot_id: str,relation_id: str,request: Request):
    request.state.audit_target=relation_id
    return operation(lambda store: RelationshipStore(store).validate(source_id,snapshot_id,relation_id,
                      allow_untrusted=local_tls_allowed(request)))


@router.put("/{source_id}/catalog/{snapshot_id}/relationships/{relation_id}/decision")
def decide_relationship(source_id: str,snapshot_id: str,relation_id: str,spec: Decision,request: Request):
    request.state.audit_target=relation_id
    return operation(lambda store: RelationshipStore(store).decide(source_id,snapshot_id,relation_id,spec))


@router.post("/{source_id}/catalog/{snapshot_id}/semantics/generate")
def generate_semantics(source_id: str,snapshot_id: str):
    return operation(lambda store: SemanticStore(store).generate(source_id,snapshot_id))


@router.get("/{source_id}/catalog/{snapshot_id}/objects/{object_no}/semantics")
def semantic_object(source_id: str,snapshot_id: str,object_no: int = Path(...,ge=1,le=10000)):
    return operation(lambda store: SemanticStore(store).object(source_id,snapshot_id,object_no))


@router.put("/{source_id}/catalog/{snapshot_id}/objects/{object_no}/semantics/{ordinal}")
def edit_semantic(source_id: str,snapshot_id: str,spec: SemanticEdit,request: Request,
                  object_no: int = Path(...,ge=1,le=10000),ordinal: int = Path(...,ge=0,le=2147483647)):
    result=operation(lambda store: SemanticStore(store).edit(source_id,snapshot_id,object_no,ordinal,spec))
    request.state.audit_target=result["id"]
    return result


@router.put("/{source_id}/catalog/{snapshot_id}/objects/{object_no}/semantics/{ordinal}/decision")
def decide_semantic(source_id: str,snapshot_id: str,spec: Decision,request: Request,
                    object_no: int = Path(...,ge=1,le=10000),ordinal: int = Path(...,ge=0,le=2147483647)):
    result=operation(lambda store: SemanticStore(store).decide(source_id,snapshot_id,object_no,ordinal,spec))
    request.state.audit_target=result["id"]
    return result


@router.get("/{source_id}/catalog/{snapshot_id}/objects/{object_no}/metrics")
def list_metrics(source_id: str,snapshot_id: str,object_no: int = Path(...,ge=1,le=10000),
                 related_target: str | None = Query(None,max_length=257),
                 related_column: str | None = Query(None,max_length=128)):
    return operation(lambda store: MetricStore(store).list(source_id,snapshot_id,object_no,
                     related_target=related_target,related_column=related_column))


@router.post("/{source_id}/catalog/{snapshot_id}/objects/{object_no}/metrics",status_code=201)
def create_metric(source_id: str,snapshot_id: str,spec: MetricEdit,request: Request,
                  object_no: int = Path(...,ge=1,le=10000)):
    result=operation(lambda store: MetricStore(store).save(source_id,snapshot_id,object_no,spec))
    request.state.audit_target=result["id"]
    return result


@router.put("/{source_id}/catalog/{snapshot_id}/objects/{object_no}/metrics/{metric_id}")
def edit_metric(source_id: str,snapshot_id: str,metric_id: str,spec: MetricEdit,request: Request,
                object_no: int = Path(...,ge=1,le=10000)):
    result=operation(lambda store: MetricStore(store).save(source_id,snapshot_id,object_no,spec,metric_id))
    request.state.audit_target=result["id"]
    return result


@router.put("/{source_id}/catalog/{snapshot_id}/objects/{object_no}/metrics/{metric_id}/decision")
def decide_metric(source_id: str,snapshot_id: str,metric_id: str,spec: MetricDecision,request: Request,
                  object_no: int = Path(...,ge=1,le=10000)):
    result=operation(lambda store: MetricStore(store).decide(source_id,snapshot_id,object_no,metric_id,spec))
    request.state.audit_target=result["id"]
    return result


@router.post("/{source_id}/catalog/{snapshot_id}/objects/{object_no}/metrics/{metric_id}/preview")
def preview_metric(source_id: str,snapshot_id: str,metric_id: str,spec: PreviewRequest,request: Request,
                   object_no: int = Path(...,ge=1,le=10000)):
    request.state.audit_target=metric_id
    return operation(lambda store: SourcePreview(store).run(source_id,snapshot_id,object_no,metric_id,spec,
                      allow_untrusted=local_tls_allowed(request)))
