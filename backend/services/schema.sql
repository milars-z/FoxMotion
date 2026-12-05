CREATE TABLE IF NOT EXISTS jobs (
 job_id TEXT PRIMARY KEY, mode TEXT NOT NULL, prompt TEXT NOT NULL,
 parameters_json TEXT NOT NULL, input_files_json TEXT NOT NULL, backend TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('queued','running','completed','failed','canceled','interrupted')),
 created_at TEXT NOT NULL, started_at TEXT, finished_at TEXT, output_path TEXT,
 error_message TEXT, comfy_prompt_id TEXT, stage TEXT NOT NULL, cancel_requested INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS jobs_queue ON jobs(status,created_at);
CREATE UNIQUE INDEX IF NOT EXISTS one_running ON jobs(status) WHERE status='running';
CREATE TABLE IF NOT EXISTS worker_state (id INTEGER PRIMARY KEY CHECK(id=1), heartbeat TEXT NOT NULL, backend TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS game_assets (
 id TEXT PRIMARY KEY, job_id TEXT NOT NULL, recipe TEXT NOT NULL, context TEXT NOT NULL,
 status TEXT NOT NULL, stage TEXT NOT NULL, created TEXT NOT NULL, summary TEXT NOT NULL DEFAULT '{}',
 bytes INTEGER, seconds REAL
);
CREATE INDEX IF NOT EXISTS game_assets_job ON game_assets(job_id);
CREATE TABLE IF NOT EXISTS game_projects(id TEXT PRIMARY KEY,name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS game_characters(id TEXT PRIMARY KEY,project_id TEXT NOT NULL,profile TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS game_refs(id TEXT PRIMARY KEY,character_id TEXT NOT NULL,purpose TEXT NOT NULL,label TEXT NOT NULL,
 position INTEGER NOT NULL,name TEXT NOT NULL,mime TEXT NOT NULL,size INTEGER NOT NULL,digest TEXT NOT NULL,content BLOB NOT NULL);
CREATE INDEX IF NOT EXISTS game_refs_owner ON game_refs(character_id,position);
CREATE TABLE IF NOT EXISTS game_dispatch(job_id TEXT PRIMARY KEY,priority INTEGER NOT NULL,retries INTEGER NOT NULL,
 attempt INTEGER NOT NULL DEFAULT 0,gpu TEXT,vram_mib INTEGER,ram_mib INTEGER);
CREATE TABLE IF NOT EXISTS game_attempts(job_id TEXT NOT NULL,attempt INTEGER NOT NULL,status TEXT NOT NULL,
 started TEXT NOT NULL,ended TEXT NOT NULL,seconds REAL NOT NULL,rate REAL NOT NULL,cost REAL NOT NULL,error TEXT,
 PRIMARY KEY(job_id,attempt));
CREATE TABLE IF NOT EXISTS game_policy(id INTEGER PRIMARY KEY,paused INTEGER NOT NULL DEFAULT 0,hourly REAL NOT NULL DEFAULT 0,
 last_mode TEXT,last_profile TEXT,last_lora TEXT,idle_seconds REAL NOT NULL DEFAULT 0,busy_seconds REAL NOT NULL DEFAULT 0);
INSERT OR IGNORE INTO game_policy(id) VALUES(1);
CREATE TABLE IF NOT EXISTS game_reviews(asset_id TEXT PRIMARY KEY,accepted INTEGER NOT NULL);

CREATE TABLE IF NOT EXISTS agent_receipts(scope TEXT NOT NULL,key TEXT NOT NULL,digest TEXT NOT NULL,response TEXT NOT NULL,PRIMARY KEY(scope,key));
CREATE TABLE IF NOT EXISTS agent_batches(id TEXT PRIMARY KEY,created TEXT NOT NULL,tier TEXT NOT NULL,paused INTEGER NOT NULL DEFAULT 0,budget REAL NOT NULL,max_retries INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS agent_items(job_id TEXT PRIMARY KEY,batch_id TEXT NOT NULL,asset_id TEXT NOT NULL,position INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS agent_items_batch ON agent_items(batch_id,position);
CREATE TABLE IF NOT EXISTS agent_feedback(id TEXT PRIMARY KEY,asset_id TEXT NOT NULL,created TEXT NOT NULL,payload TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS agent_feedback_asset ON agent_feedback(asset_id);

CREATE VIEW IF NOT EXISTS agent_usage AS SELECT b.id,b.paused,b.budget,
 coalesce((SELECT sum(a.seconds) FROM game_attempts a JOIN agent_items i USING(job_id)
 JOIN jobs j USING(job_id) WHERE i.batch_id=b.id AND j.backend='comfyui'),0) AS spent
 FROM agent_batches b;

CREATE TABLE IF NOT EXISTS game_engine_runs(job_id TEXT NOT NULL,attempt INTEGER NOT NULL,
 started_ms INTEGER NOT NULL,ended_ms INTEGER NOT NULL,PRIMARY KEY(job_id,attempt));
CREATE TABLE IF NOT EXISTS game_render_times(asset_id TEXT PRIMARY KEY,started TEXT NOT NULL,ended TEXT);
