from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional
import json
import os
import shutil
import uuid
import jwt
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, File, HTTPException, Query, Response, UploadFile, status
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.requests import Request
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, create_engine, inspect, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, declarative_base, sessionmaker
from backend.programs_api import catalog_router
from backend.security import check_password, hash_password, jwt_signing_key

# 1. 기본 설정
BASE_DIR = Path(__file__).resolve().parent
ROOT_DIR = BASE_DIR.parent
load_dotenv(BASE_DIR / ".env")

SECRET_KEY = jwt_signing_key(os.getenv("SUON_JWT_SECRET"))
PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "http://localhost:8000").rstrip("/")
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_HOURS = 24

MAX_FILE_SIZE = 10 * 1024 * 1024       # 파일당 최대 10MB
MAX_TOTAL_FILE_SIZE = 40 * 1024 * 1024 # 사용자당 전체 최대 40MB
ALLOWED_GUIDE_EXTS = (".png", ".jpg", ".jpeg", ".webp")

UPLOAD_DIR = BASE_DIR / "uploads"
GUIDE_UPLOAD_DIR = UPLOAD_DIR / "guides"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
GUIDE_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

# .env에 DATABASE_URL이 있으면 클라우드 PostgreSQL(Supabase) 사용, 없으면 로컬 SQLite 사용
DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{BASE_DIR / 'suon.db'}")
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql://", 1)

connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(DATABASE_URL, connect_args=connect_args, pool_pre_ping=True)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


# 2. DB 모델
class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    student_id = Column(String(20), unique=True, index=True, nullable=False)
    password = Column(String(200), default="", nullable=False)
    name = Column(String(50), default="", nullable=False)
    major = Column(String(50), default="", nullable=False)
    grade = Column(String(20), default="선택 안됨", nullable=False)
    career = Column(String(100), default="선택 안됨", nullable=False)
    keywords = Column(Text, default="[]", nullable=False)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))


class UserProgramState(Base):
    __tablename__ = "user_program_states"
    __table_args__ = (UniqueConstraint("user_id", "program_id", name="uq_user_program"),)

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    program_id = Column(Integer, nullable=False, index=True)
    liked = Column(Boolean, default=False, nullable=False)
    applied = Column(Boolean, default=False, nullable=False)
    completed = Column(Boolean, default=False, nullable=False)
    starred = Column(Boolean, default=False, nullable=False)
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))


class Todo(Base):
    __tablename__ = "todos"

    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    date = Column(String(10), nullable=False, index=True)
    text = Column(String(200), nullable=False)
    done = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))


class ProgramRecord(Base):
    __tablename__ = "program_records"
    __table_args__ = (UniqueConstraint("user_id", "program_id", name="uq_user_program_record"),)

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    program_id = Column(Integer, nullable=False, index=True)
    note = Column(Text, default="", nullable=False)
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))


class RecordFile(Base):
    __tablename__ = "record_files"

    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    program_id = Column(Integer, nullable=False, index=True)
    original_name = Column(String(255), nullable=False)
    stored_path = Column(String(500), nullable=False)
    size = Column(Integer, nullable=False)
    content_type = Column(String(100), default="application/octet-stream", nullable=False)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))


class MajorGuide(Base):
    __tablename__ = "major_guides"

    guide_id = Column(String(50), primary_key=True, index=True)
    name = Column(String(100), default="", nullable=False)
    en = Column(String(150), default="", nullable=False)
    cover_path = Column(String(500), nullable=True)
    detail_path = Column(String(500), nullable=True)
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))


Base.metadata.create_all(bind=engine)

# 기존 DB 마이그레이션 (SQLite & PostgreSQL 공통 지원)
inspector = inspect(engine)
cols = [col["name"] for col in inspector.get_columns("users")]
with engine.begin() as conn:
    if "password" not in cols:
        conn.exec_driver_sql("ALTER TABLE users ADD COLUMN password VARCHAR(200) NOT NULL DEFAULT ''")
    if "name" not in cols:
        conn.exec_driver_sql("ALTER TABLE users ADD COLUMN name VARCHAR(50) NOT NULL DEFAULT ''")
    if "major" not in cols:
        conn.exec_driver_sql("ALTER TABLE users ADD COLUMN major VARCHAR(50) NOT NULL DEFAULT ''")
    if "grade" not in cols:
        conn.exec_driver_sql("ALTER TABLE users ADD COLUMN grade VARCHAR(20) NOT NULL DEFAULT '선택 안됨'")
    else:
        try:
            conn.exec_driver_sql("ALTER TABLE users ALTER COLUMN grade SET DEFAULT '선택 안됨'")
        except Exception:
            pass
    if "career" not in cols:
        conn.exec_driver_sql("ALTER TABLE users ADD COLUMN career VARCHAR(100) NOT NULL DEFAULT '선택 안됨'")
    else:
        try:
            conn.exec_driver_sql("ALTER TABLE users ALTER COLUMN career SET DEFAULT '선택 안됨'")
        except Exception:
            pass
    if "keywords" not in cols:
        conn.exec_driver_sql("ALTER TABLE users ADD COLUMN keywords TEXT NOT NULL DEFAULT '[]'")


# 3. 요청/응답 스키마
class LoginRequest(BaseModel):
    student_id: str = Field(..., min_length=4, max_length=20, examples=["202312345"])
    password: str = Field(min_length=1, max_length=200)


class RegisterRequest(BaseModel):
    student_id: str = Field(..., min_length=4, max_length=20, examples=["202312345"])
    password: str = Field(min_length=1, max_length=200)
    name: Optional[str] = None
    major: Optional[str] = None
    grade: Optional[str] = None
    career: Optional[str] = None
    keywords: Optional[list[str]] = None


class UserResponse(BaseModel):
    id: int
    student_id: str
    name: str
    major: str
    grade: str
    career: str
    keywords: list[str]


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserResponse


class CareerUpdateRequest(BaseModel):
    career: str = Field(..., min_length=1, max_length=100, examples=["데이터 엔지니어"])


class ProfileUpdateRequest(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=50, examples=["김수온"])
    major: Optional[str] = Field(None, min_length=1, max_length=50, examples=["컴퓨터공학과"])
    grade: Optional[str] = Field(None, min_length=1, max_length=20, examples=["3학년"])
    career: Optional[str] = Field(None, min_length=1, max_length=100, examples=["백엔드 개발자"])
    keywords: Optional[list[str]] = Field(None, examples=[["IT · 개발", "공모전", "멘토링"]])


class ProgramStatesResponse(BaseModel):
    liked: list[int]
    applied: list[int]
    completed: list[int]
    stars: list[int]


class TodoCreateRequest(BaseModel):
    date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    text: str = Field(..., min_length=1, max_length=180)


class TodoUpdateRequest(BaseModel):
    date: Optional[str] = Field(None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    text: Optional[str] = Field(None, min_length=1, max_length=180)
    done: Optional[bool] = None


class TodoResponse(BaseModel):
    id: str
    date: str
    text: str
    done: bool

    class Config:
        from_attributes = True


class NoteUpdateRequest(BaseModel):
    note: str = Field("", max_length=20000)


class RecordFileResponse(BaseModel):
    id: str
    programId: int
    name: str
    size: int
    url: str


class ProgramRecordResponse(BaseModel):
    programId: int
    note: str
    files: list[RecordFileResponse]


class AllRecordsResponse(BaseModel):
    notes: dict[str, str]
    files: list[RecordFileResponse]


class GuideMediaResponse(BaseModel):
    id: str
    name: str = ""
    en: str = ""
    image: Optional[str] = None
    detailImage: Optional[str] = None


# 4. FastAPI 앱 및 CORS / 정적 파일 설정
app = FastAPI(title="SU:ON Backend API", version="1.2.0")


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, error: RequestValidationError):
    root = request.scope.get("root_path", "")
    if request.url.path in (f"{root}/api/v1/auth/login", f"{root}/api/v1/auth/register"):
        return JSONResponse(status_code=422, content={"detail": "학번과 비밀번호 입력을 확인해 주세요."})
    return await request_validation_exception_handler(request, error)


app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    expose_headers=["Content-Disposition"],
    allow_headers=["*"],
)
app.mount("/uploads", StaticFiles(directory=str(UPLOAD_DIR)), name="uploads")

security = HTTPBearer()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


app.include_router(catalog_router(get_db))


def create_access_token(user_id: int, student_id: str) -> str:
    expire = datetime.now(timezone.utc) + timedelta(hours=ACCESS_TOKEN_EXPIRE_HOURS)
    payload = {"sub": str(user_id), "student_id": student_id, "exp": expire}
    return jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)


def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(security),
    db: Session = Depends(get_db),
) -> User:
    token = credentials.credentials
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        user_id = int(payload.get("sub"))
    except Exception:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="유효하지 않은 로그인 토큰입니다.")

    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="존재하지 않는 사용자입니다.")
    return user


def serialize_user(user: User) -> UserResponse:
    try:
        kw_list = json.loads(user.keywords) if user.keywords else []
        if not isinstance(kw_list, list):
            kw_list = []
    except Exception:
        kw_list = []
    return UserResponse(
        id=user.id,
        student_id=user.student_id,
        name=user.name or "",
        major="컴퓨터공학과" if user.major == "cs" else (user.major or ""),
        grade=user.grade or "선택 안됨",
        career=user.career or "선택 안됨",
        keywords=kw_list,
    )


def get_or_create_program_state(db: Session, user_id: int, program_id: int) -> UserProgramState:
    row = (
        db.query(UserProgramState)
        .filter(UserProgramState.user_id == user_id, UserProgramState.program_id == program_id)
        .first()
    )
    if not row:
        row = UserProgramState(user_id=user_id, program_id=program_id)
        db.add(row)
        db.flush()
    return row


def serialize_file(f: RecordFile) -> RecordFileResponse:
    return RecordFileResponse(
        id=f.id,
        programId=f.program_id,
        name=f.original_name,
        size=f.size,
        url=f"/api/v1/me/records/files/{f.id}",
    )


# 5. API 엔드포인트
# --- 인증 & 마이페이지 프로필 (학과, 학년, 관심 진로, 키워드) ---
@app.post("/api/v1/auth/register", response_model=LoginResponse, status_code=status.HTTP_201_CREATED)
def register(req: RegisterRequest, db: Session = Depends(get_db)):
    student_id = req.student_id.strip()
    if not student_id.isdigit():
        raise HTTPException(status_code=400, detail="학번은 숫자만 입력해 주세요.")

    existing = db.query(User).filter(User.student_id == student_id).first()
    if existing:
        raise HTTPException(status_code=409, detail="이미 가입된 학번입니다. 로그인을 이용해 주세요.")

    name_val = req.name.strip() if (req.name and req.name.strip()) else ""
    major_val = req.major.strip() if (req.major and req.major.strip()) else ""
    grade_val = req.grade.strip() if (req.grade and req.grade.strip()) else "선택 안됨"
    career_val = req.career.strip() if (req.career and req.career.strip()) else "선택 안됨"

    cleaned_kw = []
    if req.keywords:
        for kw in req.keywords:
            item = str(kw).strip()
            if item and item not in cleaned_kw:
                cleaned_kw.append(item)

    user = User(
        student_id=student_id,
        password=hash_password(req.password),
        name=name_val,
        major=major_val,
        grade=grade_val,
        career=career_val,
        keywords=json.dumps(cleaned_kw, ensure_ascii=False),
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="이미 가입된 학번입니다. 로그인을 이용해 주세요.")
    db.refresh(user)

    token = create_access_token(user.id, user.student_id)
    return LoginResponse(access_token=token, user=serialize_user(user))


@app.post("/api/v1/auth/login", response_model=LoginResponse)
def login(req: LoginRequest, db: Session = Depends(get_db)):
    student_id = req.student_id.strip()
    if not student_id.isdigit():
        raise HTTPException(status_code=400, detail="학번은 숫자만 입력해 주세요.")

    user = db.query(User).filter(User.student_id == student_id).first()
    if not user:
        raise HTTPException(status_code=401, detail="비밀번호를 다시 입력해주세요.")

    stored_password = user.password
    valid, upgrade = check_password(stored_password, req.password)
    if not valid:
        raise HTTPException(status_code=401, detail="비밀번호를 다시 입력해주세요.")
    if upgrade:
        changed = db.execute(update(User).where(User.id == user.id, User.password == stored_password)
                             .values(password=hash_password(req.password))).rowcount
        if not changed:
            db.rollback()
            db.refresh(user)
            if not check_password(user.password, req.password)[0]:
                raise HTTPException(status_code=401, detail="비밀번호를 다시 입력해주세요.")
        else:
            db.commit()

    token = create_access_token(user.id, user.student_id)
    return LoginResponse(access_token=token, user=serialize_user(user))


@app.get("/api/v1/users/me", response_model=UserResponse)
def read_me(current_user: User = Depends(get_current_user)):
    return serialize_user(current_user)


@app.delete("/api/v1/users/me", status_code=status.HTTP_204_NO_CONTENT)
def delete_me(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    user_folder = UPLOAD_DIR / str(current_user.id)
    if user_folder.exists() and user_folder.is_dir():
        shutil.rmtree(user_folder, ignore_errors=True)

    db.query(RecordFile).filter(RecordFile.user_id == current_user.id).delete(synchronize_session=False)
    db.query(ProgramRecord).filter(ProgramRecord.user_id == current_user.id).delete(synchronize_session=False)
    db.query(Todo).filter(Todo.user_id == current_user.id).delete(synchronize_session=False)
    db.query(UserProgramState).filter(UserProgramState.user_id == current_user.id).delete(synchronize_session=False)
    db.delete(current_user)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@app.patch("/api/v1/users/me/profile", response_model=UserResponse)
def update_my_profile(
    req: ProfileUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if req.name is not None:
        name = req.name.strip()
        if not name:
            raise HTTPException(status_code=400, detail="이름을 입력해 주세요.")
        current_user.name = name

    if req.major is not None:
        major = req.major.strip()
        if not major:
            raise HTTPException(status_code=400, detail="학과를 입력해 주세요.")
        current_user.major = major

    if req.grade is not None:
        grade = req.grade.strip()
        if not grade:
            raise HTTPException(status_code=400, detail="학년을 입력해 주세요.")
        current_user.grade = grade

    if req.career is not None:
        career = req.career.strip()
        if not career:
            raise HTTPException(status_code=400, detail="관심 진로를 입력해 주세요.")
        current_user.career = career

    if req.keywords is not None:
        cleaned = []
        for kw in req.keywords:
            item = str(kw).strip()
            if item and item not in cleaned:
                cleaned.append(item)
        current_user.keywords = json.dumps(cleaned, ensure_ascii=False)

    db.commit()
    db.refresh(current_user)
    return serialize_user(current_user)


@app.patch("/api/v1/users/me/career", response_model=UserResponse)
def update_my_career(
    req: CareerUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    career = req.career.strip()
    if not career:
        raise HTTPException(status_code=400, detail="목표 직업을 입력해 주세요.")
    current_user.career = career
    db.commit()
    db.refresh(current_user)
    return serialize_user(current_user)


# --- 개인 프로그램 상태 ---
@app.get("/api/v1/me/programs/states", response_model=ProgramStatesResponse)
def get_my_program_states(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.query(UserProgramState).filter(UserProgramState.user_id == current_user.id).all()
    return ProgramStatesResponse(
        liked=[r.program_id for r in rows if r.liked],
        applied=[r.program_id for r in rows if r.applied],
        completed=[r.program_id for r in rows if r.completed],
        stars=[r.program_id for r in rows if r.starred],
    )


@app.post("/api/v1/me/programs/{program_id}/like")
def toggle_like(program_id: int, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    row = get_or_create_program_state(db, current_user.id, program_id)
    row.liked = not row.liked
    db.commit()
    return {"programId": program_id, "liked": row.liked}


@app.post("/api/v1/me/programs/{program_id}/apply")
def toggle_apply(program_id: int, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    row = get_or_create_program_state(db, current_user.id, program_id)
    row.applied = not row.applied
    db.commit()
    return {"programId": program_id, "applied": row.applied}


@app.post("/api/v1/me/programs/{program_id}/complete")
def toggle_complete(program_id: int, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    row = get_or_create_program_state(db, current_user.id, program_id)
    row.completed = not row.completed
    db.commit()
    return {"programId": program_id, "completed": row.completed}


@app.post("/api/v1/me/programs/{program_id}/star")
def toggle_star(program_id: int, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    row = get_or_create_program_state(db, current_user.id, program_id)
    row.starred = not row.starred
    db.commit()
    return {"programId": program_id, "starred": row.starred}


# --- 캘린더 할 일 (Todos) ---
@app.get("/api/v1/me/todos", response_model=list[TodoResponse])
def get_my_todos(
    month: Optional[str] = Query(None, pattern=r"^\d{4}-\d{2}$"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    query = db.query(Todo).filter(Todo.user_id == current_user.id)
    if month:
        query = query.filter(Todo.date.like(f"{month}-%"))
    return query.order_by(Todo.date.asc(), Todo.created_at.asc()).all()


@app.post("/api/v1/me/todos", response_model=TodoResponse, status_code=status.HTTP_201_CREATED)
def create_todo(
    req: TodoCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    text = req.text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="할 일 내용을 입력해 주세요.")
    todo = Todo(user_id=current_user.id, date=req.date, text=text, done=False)
    db.add(todo)
    db.commit()
    db.refresh(todo)
    return todo


@app.patch("/api/v1/me/todos/{todo_id}", response_model=TodoResponse)
def update_todo(
    todo_id: str,
    req: TodoUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    todo = db.query(Todo).filter(Todo.id == todo_id, Todo.user_id == current_user.id).first()
    if not todo:
        raise HTTPException(status_code=404, detail="해당 할 일을 찾을 수 없습니다.")
    if req.text is not None:
        trimmed = req.text.strip()
        if not trimmed:
            raise HTTPException(status_code=400, detail="할 일 내용을 입력해 주세요.")
        todo.text = trimmed
    if req.date is not None:
        todo.date = req.date
    if req.done is not None:
        todo.done = req.done
    db.commit()
    db.refresh(todo)
    return todo


@app.delete("/api/v1/me/todos/{todo_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_todo(
    todo_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    todo = db.query(Todo).filter(Todo.id == todo_id, Todo.user_id == current_user.id).first()
    if not todo:
        raise HTTPException(status_code=404, detail="해당 할 일을 찾을 수 없습니다.")
    db.delete(todo)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- 비교과 로드맵 메모 및 증빙 파일 (Records & Files) ---
@app.get("/api/v1/me/records", response_model=AllRecordsResponse)
def get_all_my_records(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    records = db.query(ProgramRecord).filter(ProgramRecord.user_id == current_user.id).all()
    files = (
        db.query(RecordFile)
        .filter(RecordFile.user_id == current_user.id)
        .order_by(RecordFile.created_at.asc())
        .all()
    )
    notes_map = {str(r.program_id): r.note for r in records if r.note}
    return AllRecordsResponse(notes=notes_map, files=[serialize_file(f) for f in files])


@app.get("/api/v1/me/records/{program_id}", response_model=ProgramRecordResponse)
def get_program_record(
    program_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    rec = (
        db.query(ProgramRecord)
        .filter(ProgramRecord.user_id == current_user.id, ProgramRecord.program_id == program_id)
        .first()
    )
    files = (
        db.query(RecordFile)
        .filter(RecordFile.user_id == current_user.id, RecordFile.program_id == program_id)
        .order_by(RecordFile.created_at.asc())
        .all()
    )
    return ProgramRecordResponse(
        programId=program_id,
        note=rec.note if rec else "",
        files=[serialize_file(f) for f in files],
    )


@app.put("/api/v1/me/records/{program_id}/note")
def upsert_program_note(
    program_id: int,
    req: NoteUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    rec = (
        db.query(ProgramRecord)
        .filter(ProgramRecord.user_id == current_user.id, ProgramRecord.program_id == program_id)
        .first()
    )
    if not rec:
        rec = ProgramRecord(user_id=current_user.id, program_id=program_id, note=req.note)
        db.add(rec)
    else:
        rec.note = req.note
    db.commit()
    db.refresh(rec)
    return {"programId": program_id, "note": rec.note, "updatedAt": rec.updated_at.isoformat()}


@app.post("/api/v1/me/records/{program_id}/files", response_model=RecordFileResponse, status_code=status.HTTP_201_CREATED)
async def upload_record_file(
    program_id: int,
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    content = await file.read()
    size = len(content)
    if size == 0:
        raise HTTPException(status_code=400, detail="빈 파일은 업로드할 수 없습니다.")
    if size > MAX_FILE_SIZE:
        raise HTTPException(status_code=413, detail="파일당 최대 10 MB까지 업로드할 수 있습니다.")

    existing_files = db.query(RecordFile).filter(RecordFile.user_id == current_user.id).all()
    total_size = sum(f.size for f in existing_files)
    if total_size + size > MAX_TOTAL_FILE_SIZE:
        raise HTTPException(status_code=413, detail="전체 첨부 용량 40 MB를 초과했습니다.")

    file_id = str(uuid.uuid4())
    ext = Path(file.filename or "").suffix
    user_folder = UPLOAD_DIR / str(current_user.id)
    user_folder.mkdir(parents=True, exist_ok=True)
    stored_filename = f"{file_id}{ext}"
    full_path = user_folder / stored_filename
    full_path.write_bytes(content)

    record_file = RecordFile(
        id=file_id,
        user_id=current_user.id,
        program_id=program_id,
        original_name=file.filename or stored_filename,
        stored_path=f"{current_user.id}/{stored_filename}",
        size=size,
        content_type=file.content_type or "application/octet-stream",
    )
    db.add(record_file)
    db.commit()
    db.refresh(record_file)
    return serialize_file(record_file)


def get_record_file(file_id: str, current_user: User, db: Session) -> RecordFile:
    record_file = (
        db.query(RecordFile)
        .filter(RecordFile.id == file_id, RecordFile.user_id == current_user.id)
        .first()
    )
    if not record_file:
        raise HTTPException(status_code=404, detail="해당 첨부파일을 찾을 수 없습니다.")

    return record_file


@app.get("/api/v1/me/records/files/{file_id}")
def download_record_file(
    file_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    record_file = get_record_file(file_id, current_user, db)
    path = UPLOAD_DIR / record_file.stored_path
    if not path.is_file():
        raise HTTPException(status_code=404, detail="서버에 원본 파일이 없습니다. 다시 첨부해 주세요.")
    return FileResponse(path, filename=record_file.original_name, media_type="application/octet-stream")


@app.delete("/api/v1/me/records/files/{file_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_record_file(
    file_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    record_file = get_record_file(file_id, current_user, db)
    disk_path = UPLOAD_DIR / record_file.stored_path
    if disk_path.exists():
        disk_path.unlink()

    db.delete(record_file)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- 공개 전공 가이드북 및 운영자 등록 이미지 조회 ---
PUBLISHED_GUIDES = {
    "cs": ("컴퓨터공학과", "COMPUTER SCIENCE"),
    "ai-data-science": ("AI데이터과학부", "AI DATA SCIENCE"),
    "information-security": ("정보보안", "INFORMATION SECURITY"),
    "security-management": ("보안관리", "SECURITY MANAGEMENT"),
    "child-family-welfare": ("아동가족복지학과", "CHILD AND FAMILY WELFARE"),
    "clothing-textiles": ("의류학과", "CLOTHING AND TEXTILES"),
    "food-nutrition": ("식품영양학과", "FOOD AND NUTRITION"),
    "korean-language-culture": ("한국언어문화", "KOREAN LANGUAGE AND CULTURE"),
    "english-language-culture": ("영미언어문화", "ENGLISH LANGUAGE AND CULTURE"),
    "japanese-language-culture": ("일본언어문화", "JAPANESE LANGUAGE AND CULTURE"),
    "chinese-language-culture": ("중국언어문화", "CHINESE LANGUAGE AND CULTURE"),
    "russian-language-culture": ("러시아언어문화", "RUSSIAN LANGUAGE AND CULTURE"),
    "law": ("법학", "LAW"),
    "public-administration": ("행정학", "PUBLIC ADMINISTRATION"),
    "media-communication": ("미디어커뮤니케이션", "MEDIA COMMUNICATION"),
    "digital-heritage": ("디지털헤리티지", "DIGITAL HERITAGE"),
    "fire-administration": ("소방행정", "FIRE ADMINISTRATION"),
    "economics-finance": ("경제금융", "ECONOMICS AND FINANCE"),
    "business-administration": ("경영", "BUSINESS ADMINISTRATION"),
    "global-business": ("글로벌비즈니스", "GLOBAL BUSINESS"),
    "accounting": ("회계", "ACCOUNTING"),
    "hospitality-tourism-foodservice": ("호텔관광외식", "HOSPITALITY, TOURISM AND FOODSERVICE"),
    "bioengineering": ("바이오공학과", "BIOENGINEERING"),
    "civil-environmental-engineering": ("건설환경공학", "CIVIL AND ENVIRONMENTAL ENGINEERING"),
    "environmental-energy-engineering": ("환경에너지공학", "ENVIRONMENTAL AND ENERGY ENGINEERING"),
    "architecture": ("건축학", "ARCHITECTURE"),
    "urban-real-estate": ("도시부동산학", "URBAN STUDIES AND REAL ESTATE"),
    "mechanical-engineering": ("기계공학부", "MECHANICAL ENGINEERING"),
    "semiconductor-engineering": ("반도체공학과", "SEMICONDUCTOR ENGINEERING"),
    "electrical-engineering": ("전기공학", "ELECTRICAL ENGINEERING"),
    "electronics-engineering": ("전자공학", "ELECTRONICS ENGINEERING"),
    "information-communications-engineering": ("정보통신공학", "INFORMATION AND COMMUNICATIONS ENGINEERING"),
    "materials-science-engineering": ("신소재공학", "MATERIALS SCIENCE AND ENGINEERING"),
    "chemical-engineering": ("화학공학", "CHEMICAL ENGINEERING"),
}


@app.get("/api/v1/guides", response_model=list[GuideMediaResponse])
def list_guides(q: Optional[str] = Query(None), db: Session = Depends(get_db)):
    guides_map = {
        guide_id: GuideMediaResponse(id=guide_id, name=name, en=en)
        for guide_id, (name, en) in PUBLISHED_GUIDES.items()
    }

    for row in db.query(MajorGuide).filter(MajorGuide.guide_id.in_(PUBLISHED_GUIDES)):
        entry = guides_map[row.guide_id]
        if row.cover_path:
            entry.image = f"{PUBLIC_BASE_URL}/uploads/{row.cover_path}"
        if row.detail_path:
            entry.detailImage = f"{PUBLIC_BASE_URL}/uploads/{row.detail_path}"

    for file_path in sorted(GUIDE_UPLOAD_DIR.iterdir()):
        if not file_path.is_file() or file_path.suffix.lower() not in ALLOWED_GUIDE_EXTS:
            continue
        guide_id, _, kind = file_path.stem.rpartition("_")
        entry = guides_map.get(guide_id)
        if entry is None:
            continue
        if kind == "cover":
            entry.image = f"{PUBLIC_BASE_URL}/uploads/guides/{file_path.name}"
        elif kind == "detail":
            entry.detailImage = f"{PUBLIC_BASE_URL}/uploads/guides/{file_path.name}"

    results = list(guides_map.values())
    if q and q.strip():
        kw = q.strip().lower()
        results = [r for r in results if kw in r.id.lower() or kw in r.name.lower() or kw in r.en.lower()]
    return results


# --- 프론트엔드 정적 웹사이트 서빙 (가장 하단에 위치) ---
app.mount("/", StaticFiles(directory=str(ROOT_DIR), html=True), name="frontend")