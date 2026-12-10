# Runtime assembled offline from pinned Linux/amd64 ROS base; no apt/pip downloads.
FROM scratch
COPY runtime/ /
COPY profiles/ /opt/data-collection/profiles/
COPY native_p6000/ /opt/data-collection/native_p6000/
COPY model/ /opt/data-collection/model/
COPY launcher.py entrypoint.sh fixture_dds.xml external-inputs.lock.json /opt/data-collection/
ENV HOME=/home/collector PATH=/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
ENV ROS_HOME=/tmp/ros ROS_LOG_DIR=/data/ros-logs TZ=Asia/Shanghai
ENV ROS_DOMAIN_ID=0 ROS_LOCALHOST_ONLY=0 RMW_IMPLEMENTATION=rmw_fastrtps_cpp
USER 1000:1000
WORKDIR /opt/data-collection
STOPSIGNAL SIGTERM
ENTRYPOINT ["/bin/bash", "/opt/data-collection/entrypoint.sh"]
CMD ["supervise"]
LABEL org.opencontainers.image.title="CRUZR production data collection host" org.opencontainers.image.version="20261202" org.cruzr.control="external-vendor-so-manipulation-only" org.cruzr.sdk041="unverified-not-installed"
