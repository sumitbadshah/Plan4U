from pydantic import BaseModel, Field


class TopicSchema(BaseModel):
    unit: str = Field(min_length=1, max_length=200)
    title: str = Field(min_length=1, max_length=255)
    estimated_minutes: int = Field(ge=10, le=600)
    difficulty: int = Field(ge=1, le=5)
    priority: int = Field(ge=1, le=3)
    prerequisite_titles: list[str] = Field(default_factory=list)


class SyllabusSchema(BaseModel):
    subject_name: str = Field(min_length=1, max_length=200)
    topics: list[TopicSchema] = Field(default_factory=list, max_length=200)
