# Runtime assembled offline from pinned Linux/amd64 ROS base; no apt/pip downloads.
FROM scratch
COPY runtime/ /
COPY profiles/ /opt/data-collection/profiles/
COPY host_native/ /opt/data-collection/host_native/
COPY --chown=0:0 approved-release.json /etc/sojourner/approved-release.json
COPY model/ /opt/data-collection/model/
COPY launcher.py entrypoint.sh fixture_dds.xml /opt/data-collection/
ENV HOME=/home/collector PATH=/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
ENV ROS_HOME=/tmp/ros ROS_LOG_DIR=/data/ros-logs TZ=Asia/Shanghai
ENV ROS_DOMAIN_ID=193 ROS_LOCALHOST_ONLY=1 RMW_IMPLEMENTATION=rmw_fastrtps_cpp
USER 1000:1000
WORKDIR /opt/data-collection
STOPSIGNAL SIGTERM
ENTRYPOINT ["/bin/bash", "/opt/data-collection/entrypoint.sh"]
CMD ["supervise"]
