from channels.layers import get_channel_layer
from asgiref.sync import async_to_sync

channel_layer = get_channel_layer()

# Crear un grupo dinámico para los últimos 20 usuarios
def create_channel_group(group_name, objects):
    for object in objects:
        async_to_sync(channel_layer.group_add)(
            group_name,
            object
        )


def send_websocket_message(data: dict, group_name: str):
    channel_layer = get_channel_layer()
    if channel_layer:
        async_to_sync(channel_layer.group_send)(group_name, data)


async def asend_websocket_message(data: dict, group_name: str):
    channel_layer = get_channel_layer()
    await channel_layer.group_send(group_name, data)


def notify_file_ready(folder_id):
    channel_layer = get_channel_layer()
    group_name = f"file_upload_{folder_id}"
    async_to_sync(channel_layer.group_send)(
        group_name,
        {
            'type': 'file_upload_complete',
            'message': 'file_ready'
        }
    )


def server_ready_ws():
    channel_layer = get_channel_layer()
    group_name = "server_ready_refresh"
    async_to_sync(channel_layer.group_send)(
        group_name,
        {
            'type': 'send_message',
            'message': 'ready'
        }
    )


def status_deploy(project_id, msg, step):
    channel_layer = get_channel_layer()
    group_name = f"status_deploy_{project_id}"
    async_to_sync(channel_layer.group_send)(
        group_name,
        {
            'type': 'send_status_deploy',
            'message': msg,
            'step': step
        }
    )


def ws_server_consumtion(server_id, data):
    channel_layer = get_channel_layer()
    group_name = f"server_consumtion_{server_id}"
    async_to_sync(channel_layer.group_send)(
        group_name,
        {
            'type': 'server_consumtion',
            'message': data,
        }
    )