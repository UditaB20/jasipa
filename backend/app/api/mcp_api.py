from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from typing import Dict, Any, List
from pydantic import BaseModel
from app.database.session import get_db
from app.mcp.server import MCPServer
from app.auth.security import require_hr
from app.services.access import get_candidate, get_job

router = APIRouter(prefix="/mcp", tags=["Model Context Protocol (MCP) ATS Connector"])

class ToolCallRequest(BaseModel):
    name: str
    arguments: Dict[str, Any]

@router.get("/tools")
def list_mcp_tools(current_user: dict = Depends(require_hr)):
    """
    Returns JSON Schema of all MCP ATS tools exposed by the JASIPA server.
    """
    return {
        "protocolVersion": "2024-11-05",
        "tools": MCPServer.list_tools()
    }

@router.post("/execute")
def execute_mcp_tool(
    req: ToolCallRequest, 
    current_user: dict = Depends(require_hr), 
    db: Session = Depends(get_db)
):
    """
    Directly invokes an ATS MCP tool with structured arguments.
    """
    # Tools only reach records of the caller's company that the caller can see (404 otherwise).
    if req.arguments.get("candidate_id") is not None:
        get_candidate(db, current_user, str(req.arguments["candidate_id"]))
    if req.arguments.get("jd_id") is not None:
        get_job(db, current_user, str(req.arguments["jd_id"]))
    if req.arguments.get("decision_id") is not None:
        from app.database.models import PanelDecision
        decision = db.query(PanelDecision).filter(PanelDecision.decision_id == str(req.arguments["decision_id"])).first()
        if decision is None or decision.candidate_id != str(req.arguments.get("candidate_id")):
            raise HTTPException(status_code=404, detail="Panel decision not found")
    try:
        result = MCPServer.execute_tool(db, req.name, req.arguments)
        return {
            "isError": False,
            "content": [{"type": "text", "text": str(result)}],
            "result": result
        }
    except Exception as e:
        return {
            "isError": True,
            "content": [{"type": "text", "text": str(e)}],
            "error": str(e)
        }
