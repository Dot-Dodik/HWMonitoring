-- Only executed by the guarded, disposable Compose recovery fixture while
-- the source server is stopped. No destinations or live contact details.
BEGIN;
INSERT INTO monitored_hosts(site,host) VALUES ('restore-queue','synthetic');
INSERT INTO checks(site,host,service,value,state)
    VALUES ('restore-queue','synthetic','CPU',1,'OK');
INSERT INTO host_cardbook(host_id,revision,contacts)
    SELECT id,1,'{}' FROM monitored_hosts WHERE site='restore-queue';
INSERT INTO notifications(check_id,state)
    SELECT c.id,s FROM checks c CROSS JOIN (VALUES ('CRIT'),('WARN'),('OK')) states(s)
    WHERE site='restore-queue';
-- Overdue, delivered and terminal failed rows. All channels are disabled.
INSERT INTO contact_queue(notification,host_id,revision,channel,person,attempts,due,delivered)
    SELECT n.id,h.id,1,'email','pic',
        CASE n.state WHEN 'CRIT' THEN 2 WHEN 'WARN' THEN 3 ELSE 5 END,
        CASE WHEN n.state='CRIT' THEN now()-interval '5 minutes' END,
        CASE WHEN n.state='WARN' THEN now() END
    FROM notifications n JOIN checks c ON c.id=n.check_id
    JOIN monitored_hosts h USING(site,host) WHERE h.site='restore-queue';
INSERT INTO webhook_queue(notification,channel,attempts,due,delivered,response)
    SELECT q.notification,'synthetic',q.attempts,q.due,q.delivered,
        CASE WHEN q.delivered IS NOT NULL THEN 204 WHEN q.due IS NULL THEN 503 END
    FROM contact_queue q JOIN monitored_hosts h ON q.host_id=h.id
    WHERE h.site='restore-queue';
-- Deliberate unused IDs simulate transaction/sequence gaps. A restore must
-- retain setval/is_called rather than resetting sequences to max(table.id).
SELECT nextval(pg_get_serial_sequence(t,'id')) FROM
    (VALUES ('monitored_hosts'),('checks'),('events'),('notifications'),('contact_queue')) tables(t)
    CROSS JOIN generate_series(1,5);
COMMIT;
