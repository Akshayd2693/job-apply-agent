import os
import logging
from datetime import datetime, timezone, timedelta
from pymongo import MongoClient, ASCENDING, DESCENDING
from pymongo.errors import DuplicateKeyError, PyMongoError
from dotenv import load_dotenv

load_dotenv()
logger = logging.getLogger(__name__)

# India Standard Time (UTC +5:30)
IST = timezone(timedelta(hours=5, minutes=30))


class JobDB:
    def __init__(self):
        mongo_uri = os.getenv("MONGO_URI", "mongodb://localhost:27017/")
        db_name = os.getenv("MONGO_DB_NAME", "job_apply_agent")

        self.client = MongoClient(mongo_uri, serverSelectionTimeoutMS=8000)
        self.db = self.client[db_name]
        self.jobs = self.db["applied_jobs"]

        # Connection verify karein
        try:
            self.client.admin.command("ping")
        except PyMongoError as e:
            logger.error(f"[MongoDB] Connection failed: {e}")
            raise

        # 1. Unique index: same platform par same job_id dubara save nahi hogi
        self.jobs.create_index(
            [("platform", ASCENDING), ("job_id", ASCENDING)],
            unique=True
        )
        # 2. Fast daily count aur summary queries ke liye index
        self.jobs.create_index(
            [("platform", ASCENDING), ("status", ASCENDING), ("processed_at", DESCENDING)]
        )

    def _get_today_start_utc(self) -> datetime:
        """IST ke hisaab se aaj raat 12:00 AM ka exact UTC timestamp nikalta hai."""
        now_ist = datetime.now(IST)
        today_start_ist = now_ist.replace(hour=0, minute=0, second=0, microsecond=0)
        return today_start_ist.astimezone(timezone.utc)

    def is_already_processed(self, platform: str, job_id: str) -> bool:
        """Check karta hai ki job pehle se DB mein hai ya nahi."""
        return self.jobs.find_one(
            {"platform": platform, "job_id": job_id},
            {"_id": 1}
        ) is not None

    def get_today_applied_count(self, platform: str) -> int:
        """Aaj (IST) is platform par kitni jobs apply ho chuki hain."""
        return self.jobs.count_documents({
            "platform": platform,
            "status": "applied",
            "processed_at": {"$gte": self._get_today_start_utc()}
        })

    def get_today_applied_jobs(self, platform: str) -> list[dict]:
        """Aaj (IST) is platform par apply hui saari jobs ki list deta hai."""
        cursor = self.jobs.find(
            {
                "platform": platform,
                "status": "applied",
                "processed_at": {"$gte": self._get_today_start_utc()}
            },
            {"_id": 0, "title": 1, "company": 1, "match_score": 1, "url": 1, "processed_at": 1}
        ).sort("processed_at", ASCENDING)
        return list(cursor)

    def get_today_stats(self, platform: str) -> dict:
        """Aaj ka complete breakdown (applied, skipped, failed) deta hai."""
        today_utc = self._get_today_start_utc()
        pipeline = [
            {"$match": {"platform": platform, "processed_at": {"$gte": today_utc}}},
            {"$group": {"_id": "$status", "count": {"$sum": 1}}}
        ]
        stats = {"applied": 0, "skipped": 0, "failed": 0}
        for row in self.jobs.aggregate(pipeline):
            if row["_id"] in stats:
                stats[row["_id"]] = row["count"]
        return stats

    def save_job(
        self,
        platform: str,
        job_id: str,
        title: str,
        company: str,
        url: str,
        match_score: int,
        status: str,
        reason: str = ""
    ):
        """Job ka result (applied / skipped / failed) save karta hai."""
        doc = {
            "platform": platform,
            "job_id": job_id,
            "title": title,
            "company": company,
            "url": url,
            "match_score": match_score,
            "status": status,
            "reason": reason,
            "processed_at": datetime.now(timezone.utc)
        }
        try:
            self.jobs.insert_one(doc)
        except DuplicateKeyError:
            pass
        except PyMongoError as e:
            logger.error(f"[MongoDB] Job save error ({job_id}): {e}")

    def close(self):
        """MongoDB connection cleanly close karta hai."""
        self.client.close()