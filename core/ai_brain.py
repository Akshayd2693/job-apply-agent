import os
import json
import re
from google import genai
from dotenv import load_dotenv

load_dotenv()


class AIBrain:
    def __init__(self, resume_path="config/resume.txt", profile_path="config/profile.json"):
        api_key = os.getenv("GEMINI_API_KEY")
        if not api_key:
            raise ValueError("GEMINI_API_KEY .env file mein missing hai!")

        self.client = genai.Client(api_key=api_key)
        self.model = "gemini-3.5-flash-lite"
        self.min_score = int(os.getenv("MIN_MATCH_SCORE", 75))

        with open(resume_path, "r", encoding="utf-8") as f:
            self.resume_text = f.read().strip()

        with open(profile_path, "r", encoding="utf-8") as f:
            self.profile = json.load(f)

    def _clean_json(self, text: str) -> dict:
        """Gemini ke response se clean JSON extract karta hai."""
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.IGNORECASE)
        return json.loads(cleaned)

    def evaluate_job(self, title: str, company: str, jd_text: str) -> dict:
        """Resume aur JD ko compare karke match_score (0-100) deta hai."""
        prompt = f"""
You are a strict technical recruiter. Compare the candidate's Resume with the Job Description below.

Candidate Resume:
{self.resume_text}

Job Title: {title}
Company: {company}
Job Description:
{jd_text[:6000]}

Return ONLY a valid JSON object with these exact keys:
{{
  "match_score": <integer from 0 to 100>,
  "should_apply": <true if match_score >= {self.min_score} else false>,
  "reason": "<1 short sentence explaining the score>"
}}
"""
        try:
            response = self.client.models.generate_content(
                model=self.model,
                contents=prompt
            )
            result = self._clean_json(response.text)
            score = int(result.get("match_score", 0))
            return {
                "match_score": score,
                "should_apply": score >= self.min_score,
                "reason": result.get("reason", "")
            }
        except Exception as e:
            return {
                "match_score": 0,
                "should_apply": False,
                "reason": f"AI evaluation error: {e}"
            }

    def answer_question(self, question: str, options: list = None) -> str:
        """Easy Apply ya Naukri chatbot ke screening question ka exact short answer deta hai."""
        options_text = f"\nAvailable options (pick EXACTLY one): {options}" if options else ""

        prompt = f"""
You are filling out a job application form on behalf of the candidate.
Use ONLY the Candidate Profile and Resume below. Be accurate, concise, and direct.

Rules:
- If the question asks for a number (years of experience, CTC, notice period), return ONLY the number (e.g., "9" or "0").
- If options are provided, return ONLY the exact matching option text.
- If it's a Yes/No question, return ONLY "Yes" or "No".
- For short text questions, reply in 1-2 short sentences max.

Candidate Profile:
{json.dumps(self.profile, indent=2)}

Candidate Resume:
{self.resume_text[:4000]}

Question: {question}{options_text}

Answer:
"""
        try:
            response = self.client.models.generate_content(
                model=self.model,
                contents=prompt
            )
            return response.text.strip().strip('"')
        except Exception:
            return ""