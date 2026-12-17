-- Run in the disposable delivery fixture. No notification leaves this transaction.
BEGIN;
DO $$
DECLARE
 a bigint;
 b bigint;
 msg text;
BEGIN
 ASSERT contact_slot('2026-01-02 00:30+00','WIB','08:00',true) = '2026-01-02 01:00+00'::timestamptz;
 ASSERT contact_slot('2026-01-02 00:30+00','WITA','08:00',true) = '2026-01-05 00:00+00'::timestamptz;
 ASSERT contact_slot('2026-01-02 00:30+00','WIT','08:00',false) = '2026-01-02 23:00+00'::timestamptz;
 ASSERT contact_slot('2026-01-02 00:00+00','WITA','08:00',true) = '2026-01-02 00:00+00'::timestamptz;
 INSERT INTO monitored_hosts(site,host) VALUES('lab','policy');
 INSERT INTO host_cardbook(host_id,contacts)
 SELECT id,'{"pic":{"email":"pic@example.invalid"},"it_ops":{"email":"ops@example.invalid"},
             "supervisor":{"email":"boss@example.invalid"}}'
 FROM monitored_hosts WHERE site='lab' AND host='policy';
 INSERT INTO contact_policy(person,daily_at,delay_minutes,cooldown_minutes)
 VALUES ('pic','08:00',0,0),('it_ops',NULL,0,10),('supervisor',NULL,15,0);
 INSERT INTO checks(site,host,service,value,state) VALUES('lab','policy','cpu',99,'CRIT') RETURNING id INTO a;
 INSERT INTO checks(site,host,service,value,state) VALUES('lab','policy','ram',80,'WARN') RETURNING id INTO b;
 ASSERT (SELECT count(*) FROM contact_queue WHERE digest_at IS NOT NULL)=1;
 SELECT contact_message(q) INTO msg FROM contact_queue q WHERE digest_at IS NOT NULL;
 ASSERT msg = 'Ringkasan (2): CRIT lab policy cpu | WARN lab policy ram', msg;
 ASSERT (SELECT count(*) FROM contact_queue q WHERE escalation AND due=now()+interval '15 minutes'
         AND contact_message(q) IS NOT NULL)=2;
 UPDATE checks SET ack='handled' WHERE id=b;
 UPDATE checks SET state='OK' WHERE id=a;
 ASSERT NOT EXISTS(SELECT FROM contact_queue q WHERE escalation AND contact_message(q) IS NOT NULL);
 SELECT contact_message(q) INTO msg FROM contact_queue q WHERE digest_at IS NOT NULL;
 ASSERT msg = 'Ringkasan (2): OK lab policy cpu | WARN lab policy ram', msg;
 UPDATE checks SET state='CRIT' WHERE id=a;
 ASSERT (SELECT count(*) FROM contact_queue q JOIN notifications n ON n.id=q.notification
         WHERE person='it_ops' AND n.check_id=a)=2; -- first CRIT + recovery
 ASSERT (SELECT count(*) FROM contact_queue q WHERE escalation AND contact_message(q) IS NOT NULL)=1;
END $$;
ROLLBACK;
