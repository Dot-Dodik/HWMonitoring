-- Dot-Dodik/cmkagent-rust emits a complete list, including cached local checks.
-- Serialize with host edits and scheduled polls. Never auto-activate a new name.
WITH locked AS MATERIALIZED (
 SELECT id FROM monitored_hosts
 WHERE site=$1 AND host=$2 AND revision=$3 AND status='enabled' AND mode='pull'
 FOR UPDATE
), accepted AS (
 UPDATE monitored_hosts h SET last_seen=statement_timestamp()
 FROM locked l WHERE h.id=l.id
 AND ($5::bytea IS NULL OR EXISTS (
     SELECT 1 FROM agent_registrations r
     WHERE r.host_id=l.id AND r.site=$1 AND r.host=$2
       AND r.host_revision=$3 AND r.leaf_pin=$5 AND r.revoked_at IS NULL
     FOR SHARE
 ))
 RETURNING h.site,h.host
), incoming AS MATERIALIZED (
 SELECT * FROM jsonb_to_recordset($4::jsonb)
 AS i(name text,reading float8,unit text,state text,summary text,perf text)
), updated AS (
 INSERT INTO checks(site,host,service,value,unit,state,decision,agent_output,agent_perfdata)
 SELECT site,host,name,reading,unit,state,'new',summary,perf
 FROM accepted CROSS JOIN incoming ORDER BY name
 ON CONFLICT(site,host,service) DO UPDATE SET
 value=excluded.value,unit=excluded.unit,seen=now(),misses=0,
 agent_output=excluded.agent_output,agent_perfdata=excluded.agent_perfdata,
 (state,changed,ack)=(
   SELECT next_state,
     CASE WHEN checks.state<>next_state THEN now() ELSE checks.changed END,
     CASE WHEN checks.state<>next_state THEN '' ELSE checks.ack END
   FROM (SELECT CASE WHEN excluded.state='UNKNOWN' OR excluded.unit='state'
         THEN excluded.state ELSE evaluate_rule(excluded.value,excluded.state,
         CASE WHEN checks.rule_unit=excluded.unit THEN checks.rule_warn END,
         checks.rule_crit) END AS next_state) AS computed
 )
 RETURNING id,value,unit,decision,state
), missing AS (
 UPDATE checks c SET misses=misses+1,
 state=CASE WHEN misses>=1 THEN 'UNKNOWN' ELSE state END,
 changed=CASE WHEN misses>=1 AND state<>'UNKNOWN' THEN now() ELSE changed END,
 ack=CASE WHEN misses>=1 THEN '' ELSE ack END
 FROM accepted a WHERE c.site=a.site AND c.host=a.host
 AND misses<2 AND NOT EXISTS (SELECT 1 FROM incoming WHERE name=c.service)
), recorded AS (
 INSERT INTO samples(check_id,value,unit,state)
 SELECT id,value,unit,state FROM updated WHERE decision='active'
 ON CONFLICT DO NOTHING
)
SELECT EXISTS(SELECT 1 FROM accepted)
