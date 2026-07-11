import json
import time
from channels.generic.websocket import AsyncWebsocketConsumer, WebsocketConsumer


class Consumer:

    async def disconnect(self, close_code):
        await self.channel_layer.group_discard(self.group_name, self.channel_name)

    async def send_message(self, event):
        await self.send(text_data=json.dumps({'data': event}))


class NotificationConsumer(Consumer, AsyncWebsocketConsumer):
    async def connect(self):
        self.group_name = 'notification'
        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await self.accept()

    async def disconnect(self, close_code):
        await self.channel_layer.group_discard(self.group_name, self.channel_name)

    async def send_extended_notification(self, event):
        await self.send(text_data=json.dumps({'message': event['message']}))

    async def send_notification(self, event):
        await self.send(text_data=json.dumps({'message': event['message']}))


class UserConsumer(Consumer, AsyncWebsocketConsumer):
    async def connect(self):
        self.group_name = self.scope['url_route']['kwargs']['user_id']
        # TODO: Añadir verificación de permisos de usuario
        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await self.accept()

    async def disconnect(self, close_code):
        await self.channel_layer.group_discard(self.group_name, self.channel_name)

    async def send_message(self, event):
        await self.send(text_data=json.dumps({'message': event['message']}))


class ProjectConsumer(Consumer, AsyncWebsocketConsumer):
    async def connect(self):
        self.group_name = self.scope['url_route']['kwargs']['project_id']
        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await self.accept()

    async def disconnect(self, close_code):
        await self.channel_layer.group_discard(self.group_name, self.channel_name)

    async def send_message(self, event):
        await self.send(text_data=json.dumps({'message': event['message']}))


class SSHConsumer(Consumer, WebsocketConsumer):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

    def connect(self):
        self.send(json.dumps({'output': None}))

    def disconnect(self, close_code):
        if self.shell:
            self.shell.close()
        if self.ssh_client:
            self.ssh_client.close()

    def receive(self, text_data):
        if self.shell:
            self.shell.send(text_data)
            time.sleep(0.1)
            output = ''
            while self.shell.recv_ready():
                output += self.shell.recv(1024).decode()

            # Filtrar el eco del comando
            output = self.filter_output(output, text_data.strip())

            # Enviar la salida filtrada al frontend
            self.send(json.dumps({'output': output}))
        else:
            self.send(json.dumps({'error': 'No SSH connection established'}))

  