"""Root-installed boot guard; not run on Windows, no user-supplied arguments."""
from networking.linux_network_worker import LinuxNetworkWorker
from networking.production_adapter import CandidateNetworkAdapter


def main():
    worker=LinuxNetworkWorker()
    # The boot service runs before tenant workload services. On any failure
    # systemd reports failure; the VM worker must require this service.
    with CandidateNetworkAdapter(None,worker).locked():
        # Apply project-only deny FIRST. A manifest invalidation failure must
        # not open the packet path; failure keeps the workload service stopped.
        worker.apply_emergency_hold()
        worker._write_manifest({'version':1,'digest':None,'blocked':True,'plans':[]})


if __name__=='__main__': main()
