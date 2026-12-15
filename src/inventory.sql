SELECT jsonb_build_object('host',h,
 'inventory',(SELECT jsonb_build_object('data',i.data,'received_at',i.received_at,
 'stale',i.received_at < now()-interval '48 hours')
 FROM host_inventory i WHERE i.host_id=h.id),
 'services',
 (SELECT coalesce(jsonb_agg(jsonb_build_object(
 'id',id,'name',service,'value',value,'unit',unit,'seen',seen,'decision',decision,
 'state',state,'misses',misses,'lifecycle',CASE WHEN decision='ignored' THEN 'ignored'
 WHEN misses=2 THEN 'vanished' ELSE decision END) ORDER BY service),'[]')
 FROM checks WHERE site=h.site AND host=h.host))
FROM monitored_hosts h WHERE id=$1
