from pydantic import BaseModel


class DocumentContent(BaseModel):
    latex_content: str
    # Which file in the project this content belongs to. Optional so legacy
    # clients (HTTP compile from before multi-file support) keep working —
    # the server falls back to the project's main.tex when absent.
    file_path: str | None = None
    # Hard compile: discard the whole build cache and redownload from S3 before
    # compiling. Off by default — it costs a full sync plus an unincremented
    # build, and is only the right answer when the incremental build is lying.
    clean: bool = False


class DocumentResponse(BaseModel):
    latex_content: str
    last_modified: str
