"""Commercial and warehouse route registration kept out of the application entry point."""

from fastapi import APIRouter

from backend.app.api.routes import (
    accounting_export,
    bank_transactions,
    business_profiles,
    calculation_projects,
    calculations,
    commercial_documents,
    customers,
    document_configurations,
    document_layouts,
    document_render,
    einvoices,
    equipment,
    incoming_documents,
    incoming_mail,
    incoming_scan,
    lexware,
    lexware_documents,
    offers,
    orders,
    procurement,
    small_parts,
    warehouse_articles,
)

router = APIRouter()
for module in (
    accounting_export,
    bank_transactions,
    business_profiles,
    document_configurations,
    document_layouts,
    document_render,
    commercial_documents,
    einvoices,
    calculations,
    calculation_projects,
    offers,
    orders,
    customers,
    procurement,
    equipment,
    # Before incoming_documents, so /incoming-documents/mail/... is not read as a document id.
    incoming_mail,
    # Same reason for /incoming-documents/scan.
    incoming_scan,
    incoming_documents,
    small_parts,
    warehouse_articles,
    lexware,
    lexware_documents,
):
    router.include_router(module.router)
