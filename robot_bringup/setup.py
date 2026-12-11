from glob import glob

from setuptools import setup

package_name = 'robot_bringup'

setup(
    name=package_name,
    version='0.1.0',
    packages=[package_name],
    data_files=[
        ('share/ament_index/resource_index/packages', ['resource/' + package_name]),
        ('share/' + package_name, ['package.xml']),
        ('share/' + package_name + '/launch', glob('launch/*.launch.py')),
        ('share/' + package_name + '/config', glob('config/*.yaml')),
    ],
    install_requires=['setuptools'],
    zip_safe=False,
    maintainer='Hiep-h',
    maintainer_email='hiepga05102005@gmail.com',
    description='TurtleBot 4 mapping, localization and speed-limited Nav2 for the delivery robot.',
    license='Apache-2.0',
    entry_points={
        'console_scripts': [
            'robot_check = robot_bringup.robot_check:main',
            'map_to_world = robot_bringup.map_to_world:main',
            'sim_people = robot_bringup.sim_people:main',
            'hri_metrics = robot_bringup.hri_metrics:main',
            'hri_eval = robot_bringup.hri_eval:main',
            'dock_localize = robot_bringup.dock_localize:main',
        ],
    },
)
