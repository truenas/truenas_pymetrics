from __future__ import annotations

from truenas_pylibzfs import kstat

from truenas_pymetrics.collectors.spec import CollectorSpec, Field, Options, Sample

__all__ = ("ARC", "FIELDS", "ARCCollector", "gauge", "total")


def gauge(name: str, unit: str, description: str) -> Field:
    return Field(name=name, kind="gauge", unit=unit, description=description)


def total(name: str, unit: str, description: str) -> Field:
    return Field(name=name, kind="total", unit=unit, description=description)


# These have the names and the order of the lines in /proc/spl/kstat/zfs/arcstats
FIELDS = (
    total("hits", "requests", "Requests for data that was in the ARC"),
    total("iohits", "requests", "Requests for data that another request was already reading from a disk"),
    total("misses", "requests", "Requests that needed a new read from a disk or the L2ARC"),
    total("demand_data_hits", "requests", "Hits of programs that read data"),
    total("demand_data_iohits", "requests", "I/O hits of programs that read data"),
    total("demand_data_misses", "requests", "Misses of programs that read data"),
    total("demand_metadata_hits", "requests", "Hits of programs that needed metadata"),
    total("demand_metadata_iohits", "requests", "I/O hits of programs that needed metadata"),
    total("demand_metadata_misses", "requests", "Misses of programs that needed metadata"),
    total("prefetch_data_hits", "requests", "Hits of the prefetch of data"),
    total("prefetch_data_iohits", "requests", "I/O hits of the prefetch of data"),
    total("prefetch_data_misses", "requests", "Misses of the prefetch of data"),
    total("prefetch_metadata_hits", "requests", "Hits of the prefetch of metadata"),
    total("prefetch_metadata_iohits", "requests", "I/O hits of the prefetch of metadata"),
    total("prefetch_metadata_misses", "requests", "Misses of the prefetch of metadata"),
    total("mru_hits", "requests", "Hits in the MRU list, which has data that was used one time recently"),
    total("mru_ghost_hits", "requests", "Misses for data that was removed from the MRU list a short time ago"),
    total("mfu_hits", "requests", "Hits in the MFU list, which has data that was used more than one time"),
    total("mfu_ghost_hits", "requests", "Misses for data that was removed from the MFU list a short time ago"),
    total("uncached_hits", "requests", "Hits for data that the ARC does not keep"),
    total("deleted", "buffers", "Buffers that were removed to make space"),
    total("mutex_miss", "buffers", "Buffers that were not removed because their lock was in use"),
    total("access_skip", "buffers", "Buffers that were already gone when their last use was updated"),
    total("evict_skip", "buffers", "Buffers that were not removed because they were in use or too new"),
    total("evict_not_enough", "times", "Times when the ARC could not remove as much as it wanted"),
    total("evict_l2_cached", "B", "Removed data that the L2ARC had"),
    total("evict_l2_eligible", "B", "Removed data that the L2ARC did not have but could have"),
    total("evict_l2_eligible_mfu", "B", "Part of evict_l2_eligible from the MFU list"),
    total("evict_l2_eligible_mru", "B", "Part of evict_l2_eligible from the MRU list"),
    total("evict_l2_ineligible", "B", "Removed data that must not go to the L2ARC"),
    total("evict_l2_skip", "buffers", "Buffers that were not removed because the L2ARC was writing them"),
    gauge("hash_elements", "buffers", "Buffers in the hash table"),
    gauge("hash_elements_max", "buffers", "Most buffers that the hash table had. ZFS 2.4 gives the current number."),
    total("hash_collisions", "buffers", "Buffers that were added to a place in the hash table that was in use"),
    gauge("hash_chains", "chains", "Places in the hash table with more than one buffer"),
    gauge("hash_chain_max", "buffers", "Most buffers that one place in the hash table had"),
    gauge("meta", "1/2^32", "Target share of metadata in the ARC"),
    gauge("pd", "1/2^32", "Target share of the MRU list in the data"),
    gauge("pm", "1/2^32", "Target share of the MRU list in the metadata"),
    gauge("c", "B", "Target size of the ARC"),
    gauge("c_min", "B", "Lowest target size"),
    gauge("c_max", "B", "Highest target size"),
    gauge("size", "B", "Size of the ARC"),
    gauge("compressed_size", "B", "Data in the ARC as it is stored, which is usually compressed"),
    gauge("uncompressed_size", "B", "Size of the data in compressed_size without the compression"),
    gauge("overhead_size", "B", "Uncompressed copies that are in use"),
    gauge("hdr_size", "B", "Headers of the buffers"),
    gauge("data_size", "B", "Buffers with data of files and volumes"),
    gauge("metadata_size", "B", "Buffers with metadata"),
    gauge("dbuf_size", "B", "Memory for dbuf structures"),
    gauge("dnode_size", "B", "Memory for dnode structures"),
    gauge("bonus_size", "B", "Memory for the bonus buffers of dnodes"),
    gauge("anon_size", "B", "Buffers in no list, most of them with data that is not written yet"),
    gauge("anon_data", "B", "Part of anon_size with data"),
    gauge("anon_metadata", "B", "Part of anon_size with metadata"),
    gauge("anon_evictable_data", "B", "Part of anon_data that nothing uses"),
    gauge("anon_evictable_metadata", "B", "Part of anon_metadata that nothing uses"),
    gauge("mru_size", "B", "Buffers in the MRU list"),
    gauge("mru_data", "B", "Part of mru_size with data"),
    gauge("mru_metadata", "B", "Part of mru_size with metadata"),
    gauge("mru_evictable_data", "B", "Part of mru_data that nothing uses"),
    gauge("mru_evictable_metadata", "B", "Part of mru_metadata that nothing uses"),
    gauge("mru_ghost_size", "B", "Data that was removed from the MRU list a short time ago. It uses no memory."),
    gauge("mru_ghost_data", "B", "Part of mru_ghost_size with data"),
    gauge("mru_ghost_metadata", "B", "Part of mru_ghost_size with metadata"),
    gauge("mru_ghost_evictable_data", "B", "Part of mru_ghost_data that nothing uses"),
    gauge("mru_ghost_evictable_metadata", "B", "Part of mru_ghost_metadata that nothing uses"),
    gauge("mfu_size", "B", "Buffers in the MFU list"),
    gauge("mfu_data", "B", "Part of mfu_size with data"),
    gauge("mfu_metadata", "B", "Part of mfu_size with metadata"),
    gauge("mfu_evictable_data", "B", "Part of mfu_data that nothing uses"),
    gauge("mfu_evictable_metadata", "B", "Part of mfu_metadata that nothing uses"),
    gauge("mfu_ghost_size", "B", "Data that was removed from the MFU list a short time ago. It uses no memory."),
    gauge("mfu_ghost_data", "B", "Part of mfu_ghost_size with data"),
    gauge("mfu_ghost_metadata", "B", "Part of mfu_ghost_size with metadata"),
    gauge("mfu_ghost_evictable_data", "B", "Part of mfu_ghost_data that nothing uses"),
    gauge("mfu_ghost_evictable_metadata", "B", "Part of mfu_ghost_metadata that nothing uses"),
    gauge("uncached_size", "B", "Buffers that the ARC removes after their use"),
    gauge("uncached_data", "B", "Part of uncached_size with data"),
    gauge("uncached_metadata", "B", "Part of uncached_size with metadata"),
    gauge("uncached_evictable_data", "B", "Part of uncached_data that nothing uses"),
    gauge("uncached_evictable_metadata", "B", "Part of uncached_metadata that nothing uses"),
    gauge("l2_ndev", "devices", "L2ARC devices of all pools"),
    total("l2_hits", "requests", "Misses of the ARC for data that was in the L2ARC"),
    total("l2_misses", "requests", "Misses of the ARC for data that was not in the L2ARC"),
    gauge("l2_prefetch_asize", "B", "Space on L2ARC devices for data that came from the prefetch"),
    gauge("l2_mru_asize", "B", "Space on L2ARC devices for data that came from the MRU list"),
    gauge("l2_mfu_asize", "B", "Space on L2ARC devices for data that came from the MFU list"),
    gauge("l2_bufc_data_asize", "B", "Space on L2ARC devices for data"),
    gauge("l2_bufc_metadata_asize", "B", "Space on L2ARC devices for metadata"),
    total("l2_feeds", "times", "Times when the L2ARC looked for data to write"),
    total("l2_rw_clash", "requests", "Misses of the L2ARC for data that it was writing"),
    total("l2_read_bytes", "B", "Data read from L2ARC devices"),
    total("l2_write_bytes", "B", "Data written to L2ARC devices"),
    total("l2_writes_sent", "requests", "Writes to L2ARC devices that were started"),
    total("l2_writes_done", "requests", "Writes to L2ARC devices that ended"),
    total("l2_writes_error", "requests", "Writes to L2ARC devices that failed"),
    total("l2_writes_lock_retry", "times", "Times when the end of a write waited for a lock"),
    total("l2_evict_lock_retry", "times", "Times when the removal from the L2ARC waited for a lock"),
    total("l2_evict_reading", "buffers", "Buffers that were removed from the L2ARC during a read"),
    total("l2_evict_l1cached", "buffers", "Buffers that were removed from the L2ARC and stayed in the ARC"),
    total("l2_free_on_write", "buffers", "Buffers that were freed only after their write to the L2ARC"),
    total("l2_abort_lowmem", "times", "Times when the L2ARC wrote nothing because its headers used too much memory"),
    total("l2_cksum_bad", "requests", "Reads from L2ARC devices with a wrong checksum"),
    total("l2_io_error", "requests", "Reads from L2ARC devices that failed"),
    gauge("l2_size", "B", "Size of the data in the L2ARC without the compression"),
    gauge("l2_asize", "B", "Space on L2ARC devices that the data uses"),
    gauge("l2_hdr_size", "B", "Memory for the headers of the data in the L2ARC"),
    total("l2_log_blk_writes", "blocks", "Log blocks written. They restore the L2ARC after an import."),
    gauge("l2_log_blk_avg_asize", "B", "Average space of a log block"),
    gauge("l2_log_blk_asize", "B", "Space on L2ARC devices for log blocks"),
    gauge("l2_log_blk_count", "blocks", "Log blocks on L2ARC devices"),
    gauge("l2_data_to_meta_ratio", "", "Average size of the data for each byte of its log blocks"),
    total("l2_rebuild_success", "times", "Times when the L2ARC of a device was restored after an import"),
    total("l2_rebuild_unsupported", "times", "Times when the restore failed because of the format of the device"),
    total("l2_rebuild_io_errors", "times", "Times when the restore failed because of an I/O error in a log block"),
    total("l2_rebuild_dh_errors", "times", "Times when the restore failed because of an I/O error in the header"),
    total("l2_rebuild_cksum_lb_errors", "blocks", "Log blocks that were not restored because of a wrong checksum"),
    total("l2_rebuild_lowmem", "times", "Times when the restore stopped because of too little memory"),
    total("l2_rebuild_size", "B", "Size of the restored data without the compression"),
    total("l2_rebuild_asize", "B", "Space on L2ARC devices of the restored data"),
    total("l2_rebuild_bufs", "buffers", "Buffers that were restored"),
    total("l2_rebuild_bufs_precached", "buffers", "Buffers that were not restored because the ARC already had them"),
    total("l2_rebuild_log_blks", "blocks", "Log blocks that were restored"),
    total("memory_throttle_count", "times", "Times when a write waited because of too little memory"),
    total("memory_direct_count", "times", "Times when a program that needed memory made the ARC smaller"),
    total("memory_indirect_count", "times", "Times when the kernel made the ARC smaller in the background"),
    gauge("memory_all_bytes", "B", "Memory of the system"),
    gauge("memory_free_bytes", "B", "Memory that the ARC sees as free"),
    gauge("memory_available_bytes", "B", "Memory by which the ARC can grow. Below zero, the ARC must shrink."),
    gauge("arc_no_grow", "", "1 while the ARC must not grow, or 0"),
    gauge("arc_tempreserve", "B", "Memory that is reserved for new writes"),
    gauge("arc_loaned_bytes", "B", "Buffers that other parts of the kernel fill"),
    total("arc_prune", "times", "Times when the ARC asked a file system to release metadata"),
    gauge("arc_meta_used", "B", "Memory for metadata, headers and structures"),
    gauge("arc_dnode_limit", "B", "Target for the highest dnode_size"),
    total("async_upgrade_sync", "requests", "Prefetch reads that became urgent because a program waited for them"),
    total("predictive_prefetch", "requests", "Reads of the predictive prefetch, which guesses the next blocks"),
    total("demand_hit_predictive_prefetch", "requests", "Hits for data from the predictive prefetch"),
    total("demand_iohit_predictive_prefetch", "requests", "I/O hits for data from the predictive prefetch"),
    total("prescient_prefetch", "requests", "Reads of the prescient prefetch, which knows the next blocks"),
    total("demand_hit_prescient_prefetch", "requests", "Hits for data from the prescient prefetch"),
    total("demand_iohit_prescient_prefetch", "requests", "I/O hits for data from the prescient prefetch"),
    gauge("arc_need_free", "B", "Memory that the ARC must still free"),
    gauge("arc_sys_free", "B", "Memory that the ARC leaves free for the system"),
    gauge("arc_raw_size", "B", "Encrypted data in the ARC as it is stored"),
    total("cached_only_in_progress", "requests", "Requests for cached data only that found a read that had not ended"),
    gauge("abd_chunk_waste_size", "B", "Unused ends of memory pages in buffers"),
)


class ARCCollector:
    def __init__(self, options: Options) -> None: ...

    def open(self) -> None: ...

    def close(self) -> None: ...

    def read(self) -> dict[str, Sample]:
        stats = kstat.get_arcstats()
        return {"arc": Sample(name="arc", values=tuple(getattr(stats, field.name, None) for field in FIELDS))}


# There are no reset fields. The totals start again only at a boot, and the boot ID shows that.
ARC = CollectorSpec(name="arc", interval=60, fields=FIELDS, create=ARCCollector)
