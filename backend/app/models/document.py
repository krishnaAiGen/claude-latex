from pydantic import BaseModel


class DocumentContent(BaseModel):
    latex_content: str
    # Which file in the project this content belongs to. Optional so legacy
    # clients (HTTP compile from before multi-file support) keep working —
    # the server falls back to the project's main.tex when absent.
    file_path: str | None = None


class DocumentResponse(BaseModel):
    latex_content: str
    last_modified: str
