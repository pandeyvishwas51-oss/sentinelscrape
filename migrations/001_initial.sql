-- Initial database schema for SentinelScrape

-- Target sites being monitored
CREATE TABLE IF NOT EXISTS target_sites (
    id SERIAL PRIMARY KEY,
    domain VARCHAR(255) UNIQUE NOT NULL,
    url VARCHAR(2048) NOT NULL,
    active BOOLEAN DEFAULT true,
    probe_interval_minutes INT DEFAULT 5,
    created_at TIMESTAMP DEFAULT NOW(),
    updated_at TIMESTAMP DEFAULT NOW()
);

-- Individual probe results
CREATE TABLE IF NOT EXISTS probe_results (
    id SERIAL PRIMARY KEY,
    job_id VARCHAR(255) NOT NULL,
    target_domain VARCHAR(255) NOT NULL,
    profile JSONB NOT NULL,
    success BOOLEAN NOT NULL,
    response_type VARCHAR(50) NOT NULL,
    challenge_type VARCHAR(50),
    latency_ms FLOAT NOT NULL,
    consistency_score FLOAT DEFAULT 0.0,
    node_id VARCHAR(255),
    created_at TIMESTAMP DEFAULT NOW()
);

-- Create indexes for fast querying
CREATE INDEX IF NOT EXISTS idx_probe_results_domain ON probe_results(target_domain);
CREATE INDEX IF NOT EXISTS idx_probe_results_created ON probe_results(created_at);
CREATE INDEX IF NOT EXISTS idx_probe_results_success ON probe_results(target_domain, success, created_at);

-- Detection change alerts
CREATE TABLE IF NOT EXISTS detection_alerts (
    id SERIAL PRIMARY KEY,
    target_domain VARCHAR(255) NOT NULL,
    changed_features JSONB NOT NULL,
    confidence FLOAT NOT NULL,
    recommended_action TEXT,
    resolved BOOLEAN DEFAULT false,
    created_at TIMESTAMP DEFAULT NOW()
);

-- Active patches per domain
CREATE TABLE IF NOT EXISTS active_patches (
    id SERIAL PRIMARY KEY,
    target_domain VARCHAR(255) UNIQUE NOT NULL,
    patch_name VARCHAR(255) NOT NULL,
    patch_config JSONB NOT NULL,
    success_rate FLOAT NOT NULL,
    validated_at TIMESTAMP NOT NULL,
    created_at TIMESTAMP DEFAULT NOW(),
    updated_at TIMESTAMP DEFAULT NOW()
);

-- Fingerprint history
CREATE TABLE IF NOT EXISTS fingerprint_history (
    id SERIAL PRIMARY KEY,
    target_domain VARCHAR(255) NOT NULL,
    profile JSONB NOT NULL,
    success_rate FLOAT,
    active BOOLEAN DEFAULT true,
    created_at TIMESTAMP DEFAULT NOW()
);

-- Detection analysis tracking
CREATE TABLE IF NOT EXISTS detection_analysis (
    id SERIAL PRIMARY KEY,
    target_domain VARCHAR(255) UNIQUE NOT NULL,
    last_analysis_at TIMESTAMP DEFAULT '1970-01-01',
    model_version VARCHAR(50),
    created_at TIMESTAMP DEFAULT NOW(),
    updated_at TIMESTAMP DEFAULT NOW()
);

-- Probe node registry
CREATE TABLE IF NOT EXISTS probe_nodes (
    id SERIAL PRIMARY KEY,
    node_id VARCHAR(255) UNIQUE NOT NULL,
    status VARCHAR(50) DEFAULT 'online',
    last_heartbeat TIMESTAMP DEFAULT NOW(),
    capabilities JSONB,
    created_at TIMESTAMP DEFAULT NOW()
);

-- Seed a safe public test target for local verification
INSERT INTO target_sites (domain, url, active, probe_interval_minutes)
VALUES ('httpbin.org', 'https://httpbin.org/get', true, 5)
ON CONFLICT (domain) DO NOTHING;
