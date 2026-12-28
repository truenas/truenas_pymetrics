from __future__ import annotations

from pathlib import Path
from types import MappingProxyType

from truenas_pymetrics.collectors.spec import CollectorSpec, Field, Options, Sample

__all__ = ("MEMINFO", "MEMORY", "MemoryCollector", "gauge")


def gauge(name: str, description: str, unit: str = "B") -> Field:
    return Field(name=name, kind="gauge", unit=unit, description=description)


# The fields by their names in /proc/meminfo. The kernel writes kB for units of 1,024 bytes.
MEMINFO = MappingProxyType(
    {
        "MemTotal": gauge("mem_total", "Memory that the system can use"),
        "MemFree": gauge("mem_free", "Memory that nothing uses"),
        "MemAvailable": gauge("mem_available", "Estimate of the memory that programs can still get without swapping"),
        "Buffers": gauge("buffers", "Cache of block devices"),
        "Cached": gauge("cached", "Cache of files, with shared memory and without the ARC"),
        "SwapCached": gauge("swap_cached", "Memory that also has a copy in the swap"),
        "Active": gauge("active", "Memory that was used recently"),
        "Inactive": gauge("inactive", "Memory that was not used recently"),
        "Active(anon)": gauge("active_anon", "Memory of programs that was used recently"),
        "Inactive(anon)": gauge("inactive_anon", "Memory of programs that was not used recently"),
        "Active(file)": gauge("active_file", "Cache of files that was used recently"),
        "Inactive(file)": gauge("inactive_file", "Cache of files that was not used recently"),
        "Unevictable": gauge("unevictable", "Memory that the kernel cannot free or swap"),
        "Mlocked": gauge("mlocked", "Memory that programs locked"),
        "SwapTotal": gauge("swap_total", "Size of the swap"),
        "SwapFree": gauge("swap_free", "Swap that nothing uses"),
        "Zswap": gauge("zswap", "Memory that the compressed swap cache uses"),
        "Zswapped": gauge("zswapped", "Size of the data in the compressed swap cache before the compression"),
        "Dirty": gauge("dirty", "Memory that waits for a write to a disk"),
        "Writeback": gauge("writeback", "Memory that is being written to a disk"),
        "AnonPages": gauge("anon_pages", "Memory of programs that does not come from a file"),
        "Mapped": gauge("mapped", "Files that programs have mapped"),
        "Shmem": gauge("shmem", "Shared memory and tmpfs"),
        "KReclaimable": gauge("kreclaimable", "Memory of the kernel that it can free"),
        "Slab": gauge("slab", "Memory for data structures of the kernel"),
        "SReclaimable": gauge("sreclaimable", "Part of slab that the kernel can free"),
        "SUnreclaim": gauge("sunreclaim", "Part of slab that the kernel cannot free"),
        "KernelStack": gauge("kernel_stack", "Stacks of the kernel for all threads"),
        "PageTables": gauge("page_tables", "Page tables of programs"),
        "SecPageTables": gauge("sec_page_tables", "Page tables of virtual machines and of the IOMMU"),
        "NFS_Unstable": gauge("nfs_unstable", "NFS data that the server has not stored yet. New kernels give 0."),
        "Bounce": gauge("bounce", "Bounce buffers of block devices"),
        "WritebackTmp": gauge("writeback_tmp", "Temporary write buffers of FUSE"),
        "CommitLimit": gauge("commit_limit", "Memory that programs can reserve when the kernel does not overcommit"),
        "Committed_AS": gauge("committed_as", "Memory that programs have reserved"),
        "VmallocTotal": gauge("vmalloc_total", "Address space for vmalloc"),
        "VmallocUsed": gauge("vmalloc_used", "Address space for vmalloc that is in use"),
        "VmallocChunk": gauge("vmalloc_chunk", "Largest free part of this address space. New kernels give 0."),
        "Percpu": gauge("percpu", "Memory for data that each CPU has for itself"),
        "HardwareCorrupted": gauge("hardware_corrupted", "Memory that the kernel does not use because of errors"),
        "AnonHugePages": gauge("anon_huge_pages", "Memory of programs in huge pages"),
        "ShmemHugePages": gauge("shmem_huge_pages", "Shared memory and tmpfs in huge pages"),
        "ShmemPmdMapped": gauge("shmem_pmd_mapped", "Shared memory that programs have mapped as huge pages"),
        "FileHugePages": gauge("file_huge_pages", "Cache of files in huge pages"),
        "FilePmdMapped": gauge("file_pmd_mapped", "Cache of files that programs have mapped as huge pages"),
        "Unaccepted": gauge("unaccepted", "Memory that a confidential virtual machine has not accepted yet"),
        "Balloon": gauge("balloon", "Memory that this virtual machine gave back to its host"),
        "HugePages_Total": gauge("hugepages_total", "Size of the pool of huge pages", "pages"),
        "HugePages_Free": gauge("hugepages_free", "Huge pages in the pool that nothing uses", "pages"),
        "HugePages_Rsvd": gauge("hugepages_rsvd", "Free huge pages in the pool that are promised to programs", "pages"),
        "HugePages_Surp": gauge("hugepages_surp", "Huge pages above the configured size of the pool", "pages"),
        "Hugepagesize": gauge("hugepage_size", "Default size of a huge page"),
        "Hugetlb": gauge("hugetlb", "Memory of the pools of huge pages of all sizes"),
        "DirectMap4k": gauge("direct_map_4k", "Memory that the kernel maps with pages of 4 KiB"),
        "DirectMap2M": gauge("direct_map_2m", "Memory that the kernel maps with pages of 2 MiB"),
        "DirectMap1G": gauge("direct_map_1g", "Memory that the kernel maps with pages of 1 GiB"),
    }
)


class MemoryCollector:
    def __init__(self, options: Options, path: Path = Path("/proc/meminfo")) -> None:
        self.path = path

    def open(self) -> None: ...

    def close(self) -> None: ...

    def read(self) -> dict[str, Sample]:
        numbers = {}
        for line in self.path.read_text().splitlines():
            name, _, value = line.partition(":")
            if name in MEMINFO:
                number, *unit = value.split()
                # The kernel writes kB for 1,024 bytes, and counts of pages have no unit
                numbers[name] = int(number) * (1024 if unit else 1)
        return {"memory": Sample(name="memory", values=tuple(numbers.get(name) for name in MEMINFO))}


MEMORY = CollectorSpec(name="memory", interval=5, fields=tuple(MEMINFO.values()), create=MemoryCollector)
